"""Deterministic assertion engine — the ONLY component allowed to decide pass/fail.

Nothing in here calls an LLM/VLM. DB checks open the services' SQLite files in
read-only mode (bypassing the service APIs, so an API that lies about state is
still caught). Invariants re-derive expected values with an *independent*
implementation (e.g. Decimal ROUND_HALF_UP tax vs. the billing service's
integer arithmetic) so a logic bug in a service cannot silently agree with
itself.
"""
from __future__ import annotations

import re
import sqlite3
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Callable

import httpx

from erp_qa.core.sandbox import Sandbox
from erp_qa.core.schemas import (
    APIAssertion,
    AssertionResult,
    DBAssertion,
    InvariantAssertion,
    UIAssertion,
)
from erp_qa.core.templating import json_path_get, render


class InconclusiveAssertion(RuntimeError):
    """The assertion's subject could not be observed (missing element / JSON key)."""


# --------------------------------------------------------------------------- helpers
def ro_query(db_path: str, sql: str, params: dict | tuple = ()) -> list[dict]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def compare(op: str, actual: Any, expected: Any) -> bool:
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if op == "gt":
        return actual > expected
    if op == "ge":
        return actual >= expected
    if op == "lt":
        return actual < expected
    if op == "le":
        return actual <= expected
    if op == "contains":
        return expected in actual
    if op == "matches":
        return re.search(str(expected), str(actual)) is not None
    raise ValueError(f"unknown op {op}")


# --------------------------------------------------------------------------- invariants
InvariantFn = Callable[[Sandbox, dict[str, Any]], tuple[bool, Any, Any, str]]
INVARIANTS: dict[str, InvariantFn] = {}


def invariant(name: str):
    def deco(fn: InvariantFn) -> InvariantFn:
        INVARIANTS[name] = fn
        return fn
    return deco


def _db(sb: Sandbox, service: str) -> str:
    path = sb.services[service].db_path
    assert path, f"{service} has no database"
    return path


def oracle_tax_cents(subtotal_cents: int, rate_bps: int) -> int:
    """Independent tax oracle (Decimal, ROUND_HALF_UP to whole minor units)."""
    tax = Decimal(subtotal_cents) * Decimal(rate_bps) / Decimal(10_000)
    return int(tax.quantize(Decimal(1), rounding=ROUND_HALF_UP))


@invariant("tax_matches_rate_table")
def _tax_matches(sb: Sandbox, p: dict) -> tuple[bool, Any, Any, str]:
    order_id = p["order_id"]
    order = ro_query(_db(sb, "crm"), "SELECT customer_id FROM orders WHERE id = ?", (order_id,))
    if not order:
        return False, None, None, f"order {order_id} not found in crm"
    region = ro_query(_db(sb, "crm"), "SELECT tax_region FROM customers WHERE id = ?", (order[0]["customer_id"],))[0]["tax_region"]
    rate = ro_query(_db(sb, "billing"), "SELECT rate_bps FROM tax_rates WHERE region = ?", (region,))
    lines = ro_query(_db(sb, "crm"), "SELECT qty, unit_price_cents FROM order_lines WHERE order_id = ?", (order_id,))
    inv = ro_query(_db(sb, "billing"), "SELECT tax_amt_cents, region FROM invoices WHERE order_id = ?", (order_id,))
    if not rate or not inv:
        return False, None, inv, f"missing rate ({bool(rate)}) or invoice ({bool(inv)})"
    subtotal = sum(l["qty"] * l["unit_price_cents"] for l in lines)
    expected = oracle_tax_cents(subtotal, rate[0]["rate_bps"])
    actual = inv[0]["tax_amt_cents"]
    ok = actual == expected and inv[0]["region"] == region
    return ok, {"tax_cents": expected, "region": region}, {"tax_cents": actual, "region": inv[0]["region"]}, \
        f"subtotal={subtotal} rate_bps={rate[0]['rate_bps']}"


@invariant("order_invoice_totals_consistent")
def _totals(sb: Sandbox, p: dict) -> tuple[bool, Any, Any, str]:
    order_id = p["order_id"]
    o = ro_query(_db(sb, "crm"), "SELECT subtotal_cents, tax_cents, total_cents, invoice_id FROM orders WHERE id = ?", (order_id,))
    i = ro_query(_db(sb, "billing"), "SELECT id, subtotal_cents, tax_amt_cents, total_cents FROM invoices WHERE order_id = ?", (order_id,))
    lines = ro_query(_db(sb, "crm"), "SELECT qty, unit_price_cents FROM order_lines WHERE order_id = ?", (order_id,))
    if not o or not i:
        return False, "order and invoice present", {"order": o, "invoice": i}, "missing record"
    o, i = o[0], i[0]
    line_sum = sum(l["qty"] * l["unit_price_cents"] for l in lines)
    checks = {
        "invoice.subtotal == sum(order_lines)": i["subtotal_cents"] == line_sum,
        "invoice.total == subtotal + tax": i["total_cents"] == i["subtotal_cents"] + i["tax_amt_cents"],
        "order.subtotal == invoice.subtotal": o["subtotal_cents"] == i["subtotal_cents"],
        "order.tax == invoice.tax": o["tax_cents"] == i["tax_amt_cents"],
        "order.total == invoice.total": o["total_cents"] == i["total_cents"],
        "order.invoice_id == invoice.id": o["invoice_id"] == i["id"],
    }
    failed = [k for k, v in checks.items() if not v]
    return not failed, "all consistent", {"order": o, "invoice": i, "line_sum": line_sum}, \
        ("failed: " + "; ".join(failed)) if failed else "ok"


@invariant("stock_ledger_consistent")
def _stock_ledger(sb: Sandbox, p: dict) -> tuple[bool, Any, Any, str]:
    """current stock == baseline stock - qty held by active (RESERVED) reservations."""
    inv = sb.services["inventory"]
    expected, actual = {}, {}
    for sku in p["skus"]:
        base = ro_query(inv.baseline_snapshot, "SELECT stock_on_hand FROM products WHERE sku = ?", (sku,))
        held = ro_query(inv.db_path,
                        "SELECT COALESCE(SUM(l.qty), 0) AS q FROM reservation_lines l JOIN reservations r "
                        "ON r.id = l.reservation_id WHERE r.status = 'RESERVED' AND l.sku = ?", (sku,))[0]["q"]
        cur = ro_query(inv.db_path, "SELECT stock_on_hand FROM products WHERE sku = ?", (sku,))
        expected[sku] = base[0]["stock_on_hand"] - held if base else None
        actual[sku] = cur[0]["stock_on_hand"] if cur else None
    return expected == actual, expected, actual, "baseline - active reservations"


@invariant("o2c_saga_complete")
def _saga(sb: Sandbox, p: dict) -> tuple[bool, Any, Any, str]:
    """A CONFIRMED order must have exactly one active reservation, invoice,
    shipment and SENT notification, all cross-referenced consistently."""
    order_id = p["order_id"]
    o = ro_query(_db(sb, "crm"), "SELECT status, invoice_id, reservation_id, shipment_id FROM orders WHERE id = ?", (order_id,))
    res = ro_query(_db(sb, "inventory"), "SELECT id, status FROM reservations WHERE order_id = ?", (order_id,))
    inv = ro_query(_db(sb, "billing"), "SELECT id FROM invoices WHERE order_id = ?", (order_id,))
    shp = ro_query(_db(sb, "fulfillment"), "SELECT id, invoice_id, status FROM shipments WHERE order_id = ?", (order_id,))
    ntf = ro_query(_db(sb, "fulfillment"), "SELECT status FROM notifications WHERE order_id = ?", (order_id,))
    actual = {"order": o, "reservations": res, "invoices": inv, "shipments": shp, "notifications": ntf}
    if not o or o[0]["status"] != "CONFIRMED":
        return False, "order CONFIRMED", actual, "order not confirmed"
    o = o[0]
    checks = {
        "one RESERVED reservation": len(res) == 1 and res[0]["status"] == "RESERVED" and res[0]["id"] == o["reservation_id"],
        "one invoice": len(inv) == 1 and inv[0]["id"] == o["invoice_id"],
        "one READY_TO_SHIP shipment": len(shp) == 1 and shp[0]["status"] == "READY_TO_SHIP"
            and shp[0]["id"] == o["shipment_id"] and shp[0]["invoice_id"] == o["invoice_id"],
        "notification SENT": len(ntf) == 1 and ntf[0]["status"] == "SENT",
    }
    failed = [k for k, v in checks.items() if not v]
    return not failed, "saga complete", actual, ("failed: " + "; ".join(failed)) if failed else "ok"


# --------------------------------------------------------------------------- evaluator
class AssertionEngine:
    def __init__(self, sandbox: Sandbox, page=None, http_headers_fn: Callable[[], dict] | None = None, *,
                 ui_resolver=None, contracts=None):
        """``ui_resolver`` (M3 grounder) may relocate the element a text check reads;
        ``contracts`` (ContractStore) may remap a renamed JSON field. Both change only
        *where* the observed value comes from - never the comparison. ``visible``/``hidden``
        checks are never healed: an absence must not be explained away."""
        self.sb = sandbox
        self.page = page
        self._headers = http_headers_fn or (lambda: {})
        self.ui_resolver = ui_resolver
        self.contracts = contracts

    def evaluate(self, a, variables: dict[str, Any]) -> AssertionResult:
        try:
            if isinstance(a, DBAssertion):
                return self._db(a, variables)
            if isinstance(a, APIAssertion):
                return self._api(a, variables)
            if isinstance(a, UIAssertion):
                return self._ui(a, variables)
            if isinstance(a, InvariantAssertion):
                return self._invariant(a, variables)
            raise TypeError(f"unsupported assertion {type(a).__name__}")
        except InconclusiveAssertion as exc:
            return AssertionResult(assertion_id=a.id, type=a.type, passed=False, inconclusive=True,
                                   message=f"inconclusive: {exc}")
        except Exception as exc:  # evaluation failure is a failed assertion, never a pass
            return AssertionResult(assertion_id=a.id, type=a.type, passed=False,
                                   message=f"assertion raised {type(exc).__name__}: {exc}")

    def _db(self, a: DBAssertion, v: dict) -> AssertionResult:
        rows = ro_query(_db(self.sb, a.service), a.sql, render(a.params, v))
        if a.expect_rows is not None:
            expected = render(a.expect_rows, v)
            ok = rows == expected
            return AssertionResult(assertion_id=a.id, type="db", passed=ok, expected=expected, actual=rows)
        ok = len(rows) == a.expect_row_count
        return AssertionResult(assertion_id=a.id, type="db", passed=ok, expected=a.expect_row_count, actual=len(rows))

    def _api(self, a: APIAssertion, v: dict) -> AssertionResult:
        r = httpx.get(f"{self.sb.url(a.service)}{render(a.path, v)}", headers=self._headers(), timeout=10)
        if r.status_code != a.expect_status:
            return AssertionResult(assertion_id=a.id, type="api", passed=False, expected=a.expect_status,
                                   actual=r.status_code, message="unexpected HTTP status")
        healed = None
        try:
            if self.contracts is not None:
                actual, healed = self.contracts.lookup(a.service, a.path, a.json_path, r.json())
            else:
                actual = json_path_get(r.json(), a.json_path)
        except (KeyError, IndexError) as exc:
            raise InconclusiveAssertion(f"{a.json_path} not present in response: {exc}") from exc
        expected = render(a.expected, v)
        return AssertionResult(assertion_id=a.id, type="api", passed=compare(a.op, actual, expected),
                               expected=expected, actual=actual, message=f"{a.json_path} {a.op}", healed=healed)

    def _ui(self, a: UIAssertion, v: dict) -> AssertionResult:
        if self.page is None:
            raise RuntimeError("UI assertion without a browser page")
        loc = self.page.locator(a.target.selector)
        healed = None
        if self.ui_resolver is not None and a.op in ("text_eq", "text_contains"):
            try:
                loc = self.ui_resolver.resolve(self.page, a.target, 5000, kind="read", purpose="assertion")
            except Exception as exc:
                raise InconclusiveAssertion(f"UI target {a.target.selector!r} ({a.target.intent}) not grounded: {exc}") from exc
            recs = getattr(self.ui_resolver, "_records", None)
            if recs and recs[-1].healed:
                healed = f"ui:{recs[-1].method}:{recs[-1].chosen}"
        if a.op in ("visible", "hidden"):
            vis = loc.count() > 0 and loc.first.is_visible()
            ok = vis if a.op == "visible" else not vis
            return AssertionResult(assertion_id=a.id, type="ui", passed=ok, expected=a.op, actual=vis)
        try:
            loc.first.wait_for(state="visible", timeout=5000)
        except Exception as exc:
            raise InconclusiveAssertion(f"UI target {a.target.selector!r} ({a.target.intent}) not visible") from exc
        text = loc.first.inner_text().strip()
        expected = render(a.expected, v)
        ok = text == expected if a.op == "text_eq" else expected in text
        return AssertionResult(assertion_id=a.id, type="ui", passed=ok, expected=expected, actual=text, healed=healed)

    def _invariant(self, a: InvariantAssertion, v: dict) -> AssertionResult:
        fn = INVARIANTS[a.name]
        ok, expected, actual, msg = fn(self.sb, render(a.params, v))
        return AssertionResult(assertion_id=a.id, type="invariant", passed=bool(ok), expected=expected,
                               actual=actual, message=f"{a.name}: {msg}")
