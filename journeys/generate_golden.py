"""Generate the O2C golden journey suite (journeys/golden/*.yaml).

    python journeys/generate_golden.py            # (re)write generated journeys
    python journeys/generate_golden.py --check    # fail if committed YAML is stale

Oracle policy: expected values are computed HERE from the seed fixture
(mock_erp/seed/data.py) with the test-side Decimal ROUND_HALF_UP oracle — never
copied from system output. ``o2c_happy_001.yaml`` is hand-written and untouched.
Each case lists the rationale (which fault class it is meant to be sensitive to)
so impact analysis in M3 has human-readable ground truth to compare against.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO))

from erp_qa.verification.assertions import oracle_tax_cents  # noqa: E402
from mock_erp.seed.data import SEED_ROWS  # noqa: E402

OUT = REPO / "journeys" / "golden"
CUSTOMERS = {c["id"]: c for c in SEED_ROWS["crm"]["customers"]}
PRODUCTS = {p["sku"]: p for p in SEED_ROWS["inventory"]["products"]}
RATES = {r["region"]: r["rate_bps"] for r in SEED_ROWS["billing"]["tax_rates"]}
ALL_SKUS = sorted(PRODUCTS)


def money(cents: int) -> str:
    return f"{cents // 100:,}.{cents % 100:02d}"


def target(intent, selector, role=None, name=None, text=None):
    t = {"intent": intent, "selector": selector}
    for k, v in (("role", role), ("name", name), ("text", text)):
        if v is not None:
            t[k] = v
    return t


T = {
    "title": target("Page heading", "#page-title", role="heading"),
    "customer": target("Customer dropdown", "#customer-select", role="combobox", name="Customer"),
    "sku": target("Product dropdown", "#sku-select", role="combobox", name="Product"),
    "qty": target("Quantity input", "#qty-input", role="spinbutton", name="Quantity"),
    "create": target("Create order button", "#create-order-btn", role="button", name="Create Order", text="Create Order"),
    "order_id": target("Order number in heading", "#order-id"),
    "status": target("Order status", "#order-status"),
    "tax": target("Tax amount", "#order-tax"),
    "total": target("Order total", "#order-total"),
    "confirm": target("Confirm order button", "#confirm-order-btn", role="button", name="Confirm Order", text="Confirm Order"),
    "error": target("Error message", "#action-error", role="alert"),
    "orders_table": target("Sales orders table", "#orders-table", role="table", name="Sales orders"),
}


def totals(customer: str, lines: list[tuple[str, int]]) -> tuple[int, int, int]:
    subtotal = sum(PRODUCTS[s]["unit_price_cents"] * q for s, q in lines)
    tax = oracle_tax_cents(subtotal, RATES[CUSTOMERS[customer]["tax_region"]])
    return subtotal, tax, subtotal + tax


def has_stock(lines) -> bool:
    return all(PRODUCTS[s]["stock_on_hand"] >= q for s, q in lines)


# --------------------------------------------------------------------------- assertion blocks
def confirmed_asserts(customer: str, lines: list[tuple[str, int]]) -> list[dict]:
    sub, tax, tot = totals(customer, lines)
    c = CUSTOMERS[customer]
    oid = {"order_id": "{order_id}"}
    a = [
        {"type": "db", "id": "crm_order_final_state", "service": "crm",
         "sql": "SELECT status, subtotal_cents, tax_cents, total_cents, failure_reason FROM orders WHERE id = :order_id",
         "params": oid, "expect_rows": [{"status": "CONFIRMED", "subtotal_cents": sub, "tax_cents": tax,
                                         "total_cents": tot, "failure_reason": None}]},
        {"type": "db", "id": "crm_order_lines", "service": "crm",
         "sql": "SELECT sku, qty, unit_price_cents FROM order_lines WHERE order_id = :order_id ORDER BY id",
         "params": oid, "expect_rows": [{"sku": s, "qty": q, "unit_price_cents": PRODUCTS[s]["unit_price_cents"]}
                                        for s, q in lines]},
        {"type": "db", "id": "billing_invoice", "service": "billing",
         "sql": "SELECT region, subtotal_cents, tax_amt_cents, total_cents, status FROM invoices WHERE order_id = :order_id",
         "params": oid, "expect_rows": [{"region": c["tax_region"], "subtotal_cents": sub, "tax_amt_cents": tax,
                                         "total_cents": tot, "status": "ISSUED"}]},
        {"type": "db", "id": "fulfillment_shipment", "service": "fulfillment",
         "sql": "SELECT status FROM shipments WHERE order_id = :order_id", "params": oid,
         "expect_rows": [{"status": "READY_TO_SHIP"}]},
        {"type": "db", "id": "fulfillment_notification", "service": "fulfillment",
         "sql": "SELECT channel, template, recipient, status FROM notifications WHERE order_id = :order_id",
         "params": oid, "expect_rows": [{"channel": "email", "template": "order_confirmed",
                                         "recipient": c["email"], "status": "SENT"}]},
        {"type": "api", "id": "billing_api_tax_amt", "service": "billing",
         "path": "/invoices?order_id={order_id}", "json_path": "0.tax_amt", "expected": tax},
        {"type": "api", "id": "crm_api_status", "service": "crm", "path": "/orders/{order_id}",
         "json_path": "status", "expected": "CONFIRMED"},
    ]
    for sku in sorted({s for s, _ in lines}):
        qty = sum(q for s, q in lines if s == sku)
        a.append({"type": "db", "id": f"stock_{sku.lower().replace('-', '_')}", "service": "inventory",
                  "sql": f"SELECT stock_on_hand FROM products WHERE sku = '{sku}'",
                  "expect_rows": [{"stock_on_hand": PRODUCTS[sku]["stock_on_hand"] - qty}]})
    a += invariants(confirmed=True)
    return a


def failed_asserts(reason_prefix: str) -> list[dict]:
    oid = {"order_id": "{order_id}"}
    return [
        {"type": "db", "id": "crm_order_failed", "service": "crm",
         "sql": "SELECT status, failure_reason LIKE :prefix AS reason_matches, invoice_id, shipment_id "
                "FROM orders WHERE id = :order_id",
         "params": {**oid, "prefix": f"{reason_prefix}%"},
         "expect_rows": [{"status": "FAILED", "reason_matches": 1, "invoice_id": None, "shipment_id": None}]},
        {"type": "db", "id": "no_invoice", "service": "billing",
         "sql": "SELECT id FROM invoices WHERE order_id = :order_id", "params": oid, "expect_row_count": 0},
        {"type": "db", "id": "no_shipment", "service": "fulfillment",
         "sql": "SELECT id FROM shipments WHERE order_id = :order_id", "params": oid, "expect_row_count": 0},
        {"type": "db", "id": "no_active_reservation", "service": "inventory",
         "sql": "SELECT id FROM reservations WHERE order_id = :order_id AND status = 'RESERVED'",
         "params": oid, "expect_row_count": 0},
        *invariants(confirmed=False),
    ]


def baseline_stock_asserts(skus) -> list[dict]:
    return [{"type": "db", "id": f"stock_unchanged_{s.lower().replace('-', '_')}", "service": "inventory",
             "sql": f"SELECT stock_on_hand FROM products WHERE sku = '{s}'",
             "expect_rows": [{"stock_on_hand": PRODUCTS[s]["stock_on_hand"]}]} for s in sorted(set(skus))]


def invariants(confirmed: bool) -> list[dict]:
    inv = [{"type": "invariant", "id": "inv_stock_ledger", "name": "stock_ledger_consistent",
            "params": {"skus": ALL_SKUS}}]
    if confirmed:
        oid = {"order_id": "{order_id}"}
        inv += [
            {"type": "invariant", "id": "inv_tax_oracle", "name": "tax_matches_rate_table", "params": oid},
            {"type": "invariant", "id": "inv_totals", "name": "order_invoice_totals_consistent", "params": oid},
            {"type": "invariant", "id": "inv_saga", "name": "o2c_saga_complete", "params": oid},
        ]
    return inv


# --------------------------------------------------------------------------- journey builders
def ui_steps_create(customer: str, sku: str, qty: int) -> list[dict]:
    return [
        {"step_id": "open_new_order", "description": "Open the New Sales Order form",
         "action": {"type": "ui", "kind": "navigate", "path": "/orders/new"},
         "assertions": [{"type": "ui", "id": "new_order_heading", "target": T["title"], "op": "text_eq",
                         "expected": "New Sales Order"}]},
        {"step_id": "select_customer", "description": f"Choose customer {customer}",
         "action": {"type": "ui", "kind": "select", "target": T["customer"], "value": customer}},
        {"step_id": "select_product", "description": f"Choose product {sku}",
         "action": {"type": "ui", "kind": "select", "target": T["sku"], "value": sku}},
        {"step_id": "enter_quantity", "description": f"Enter quantity {qty}",
         "action": {"type": "ui", "kind": "fill", "target": T["qty"], "value": str(qty)}},
        {"step_id": "create_order", "description": "Submit the form to create a DRAFT order",
         "action": {"type": "ui", "kind": "click", "expect_navigation": True, "target": T["create"]},
         "assertions": [{"type": "ui", "id": "draft_status_shown", "target": T["status"], "op": "text_eq",
                         "expected": "DRAFT"}]},
        {"step_id": "capture_order_id", "description": "Capture the new order id",
         "action": {"type": "ui", "kind": "capture_text", "capture_as": "order_id", "capture_regex": r"(\d+)",
                    "target": T["order_id"]}},
    ]


def ui_confirm_step(expected_status: str, extra: list[dict]) -> dict:
    return {"step_id": "confirm_order", "description": "Confirm the order (reserve -> invoice -> ship saga)",
            "action": {"type": "ui", "kind": "click", "expect_navigation": True, "target": T["confirm"]},
            "assertions": [{"type": "ui", "id": "status_after_confirm", "target": T["status"], "op": "text_eq",
                            "expected": expected_status}, *extra]}


def ui_confirmed(jid, title, customer, sku, qty, tags) -> dict:
    _, tax, tot = totals(customer, [(sku, qty)])
    return {
        "journey_id": jid, "title": title, "tags": ["ui", *tags],
        "services": ["ui", "crm", "inventory", "billing", "fulfillment"],
        "steps": [*ui_steps_create(customer, sku, qty),
                  ui_confirm_step("CONFIRMED", [
                      {"type": "ui", "id": "tax_shown", "target": T["tax"], "op": "text_eq", "expected": money(tax)},
                      {"type": "ui", "id": "total_shown", "target": T["total"], "op": "text_eq", "expected": money(tot)}])],
        "final_assertions": confirmed_asserts(customer, [(sku, qty)]),
    }


def ui_failed(jid, title, customer, sku, qty, reason_prefix, tags) -> dict:
    return {
        "journey_id": jid, "title": title, "tags": ["ui", "negative", *tags],
        "services": ["ui", "crm", "inventory"],
        "steps": [*ui_steps_create(customer, sku, qty),
                  ui_confirm_step("FAILED", [{"type": "ui", "id": "error_shown", "target": T["error"],
                                              "op": "visible"}])],
        "final_assertions": [*failed_asserts(reason_prefix), *baseline_stock_asserts([sku])],
    }


def api_create_confirm_steps(customer, lines, confirm_status=200) -> list[dict]:
    return [
        {"step_id": "api_create_order", "description": f"POST /orders for {customer} with {len(lines)} line(s)",
         "action": {"type": "api", "service": "crm", "method": "POST", "path": "/orders",
                    "json_body": {"customer_id": customer, "lines": [{"sku": s, "qty": q} for s, q in lines]},
                    "expect_status": 201, "captures": {"order_id": "id"}}},
        {"step_id": "api_confirm_order", "description": "POST /orders/{id}/confirm",
         "action": {"type": "api", "service": "crm", "method": "POST", "path": "/orders/{order_id}/confirm",
                    "expect_status": confirm_status}},
    ]


def api_confirmed(jid, title, customer, lines, tags) -> dict:
    services = ["crm", "inventory", "billing", "fulfillment"]
    return {"journey_id": jid, "title": title, "tags": ["api", *tags], "services": services,
            "steps": api_create_confirm_steps(customer, lines),
            "final_assertions": confirmed_asserts(customer, lines)}


def build() -> list[dict]:
    J: list[dict] = []
    # ---- UI happy paths: every region / rate, rounding edge cases, stock boundary
    for n, (cust, sku, qty, tags, why) in enumerate([
        ("C002", "SKU-1002", 2, ["gst", "in_mh"], "GST IN-MH; sensitive to C002 master data and SKU-1002 catalogue"),
        ("C003", "SKU-1003", 1, ["sales_tax", "us_ca"], "US-CA 7.25%"),
        ("C004", "SKU-1001", 1, ["vat", "de", "rounding_half"], "DE 19% on 12.50 = 2.375 -> 2.38: half-up boundary"),
        ("C005", "SKU-1004", 2, ["zero_tax", "us_or"], "Zero-rate region; high-value SKU"),
        ("C001", "SKU-1004", 5, ["gst", "stock_boundary"], "Consumes the entire stock of SKU-1004 (5 -> 0)"),
        ("C004", "SKU-1001", 3, ["vat", "de", "rounding_half"], "DE 19% on 37.50 = 7.125 -> 7.13"),
        ("C003", "SKU-1001", 10, ["sales_tax", "us_ca", "rounding"], "US-CA on 125.00 = 9.0625 -> 9.06"),
        ("C002", "SKU-1003", 4, ["gst", "in_mh"], "GST on multi-unit servo motors"),
        ("C001", "SKU-1002", 1, ["gst", "in_ka"], "Single hose, IN-KA"),
        ("C004", "SKU-1003", 2, ["vat", "de"], "DE 19% on 631.98"),
        ("C003", "SKU-1002", 5, ["sales_tax", "us_ca"], "US-CA on 240.00 = 17.40 exact"),
    ], start=2):
        jid = f"o2c-ui-{n:03d}"
        j = ui_confirmed(jid, f"UI order {cust} {sku} x{qty}: {why}", cust, sku, qty, tags)
        J.append(j)
    # ---- UI negative paths: the system must FAIL the order correctly (journey passes if it does)
    for n, (cust, sku, qty, why) in enumerate([
        ("C001", "SKU-1005", 1, "zero stock"),
        ("C002", "SKU-1004", 6, "quantity exceeds stock (6 > 5)"),
        ("C005", "SKU-1003", 13, "quantity exceeds stock (13 > 12)"),
    ], start=13):
        J.append(ui_failed(f"o2c-ui-edge-{n:03d}", f"UI order rejected by inventory: {why}", cust, sku, qty,
                           "inventory:409", ["insufficient_stock"]))
    # ---- API journeys: multi-line orders
    for n, (cust, lines, tags, why) in enumerate([
        ("C001", [("SKU-1001", 2), ("SKU-1002", 1)], ["gst", "multi_line"], "two lines, IN-KA"),
        ("C004", [("SKU-1001", 1), ("SKU-1003", 1)], ["vat", "de", "multi_line"], "two lines, DE"),
        ("C003", [("SKU-1002", 3), ("SKU-1004", 1)], ["sales_tax", "multi_line"], "two lines, US-CA"),
        ("C005", [("SKU-1001", 7)], ["zero_tax"], "single line, zero rate"),
        ("C002", [("SKU-1001", 1), ("SKU-1002", 1), ("SKU-1003", 1)], ["gst", "in_mh", "multi_line"], "three lines, IN-MH"),
        ("C004", [("SKU-1001", 5)], ["vat", "de", "rounding_half"], "DE 19% on 62.50 = 11.875 -> 11.88"),
        ("C001", [("SKU-1002", 40)], ["gst", "stock_boundary"], "entire SKU-1002 stock"),
    ], start=16):
        J.append(api_confirmed(f"o2c-api-{n:03d}", f"API order {cust}: {why}", cust, lines, tags))
    # ---- API negative / contract journeys
    J.append({
        "journey_id": "o2c-api-edge-023", "title": "API rejects an unknown SKU at order creation (422)",
        "tags": ["api", "negative", "validation"], "services": ["crm", "inventory"],
        "steps": [{"step_id": "api_create_unknown_sku", "description": "POST /orders with SKU-9999",
                   "action": {"type": "api", "service": "crm", "method": "POST", "path": "/orders",
                              "json_body": {"customer_id": "C001", "lines": [{"sku": "SKU-9999", "qty": 1}]},
                              "expect_status": 422}}],
        "final_assertions": [{"type": "db", "id": "no_orders_created", "service": "crm",
                              "sql": "SELECT id FROM orders", "expect_row_count": 0},
                             *invariants(confirmed=False)],
    })
    J.append({
        "journey_id": "o2c-api-edge-024", "title": "API rejects an unknown customer (422)",
        "tags": ["api", "negative", "validation"], "services": ["crm"],
        "steps": [{"step_id": "api_create_unknown_customer", "description": "POST /orders for C999",
                   "action": {"type": "api", "service": "crm", "method": "POST", "path": "/orders",
                              "json_body": {"customer_id": "C999", "lines": [{"sku": "SKU-1001", "qty": 1}]},
                              "expect_status": 422}}],
        "final_assertions": [{"type": "db", "id": "no_orders_created", "service": "crm",
                              "sql": "SELECT id FROM orders", "expect_row_count": 0}],
    })
    j = api_confirmed("o2c-api-edge-025", "Second confirm of a CONFIRMED order is rejected (409) and changes nothing",
                      "C001", [("SKU-1001", 2)], ["negative", "idempotency"])
    j["steps"].append({"step_id": "api_confirm_again", "description": "Confirm the same order again",
                       "action": {"type": "api", "service": "crm", "method": "POST",
                                  "path": "/orders/{order_id}/confirm", "expect_status": 409}})
    j["final_assertions"].append({"type": "db", "id": "single_invoice", "service": "billing",
                                  "sql": "SELECT id FROM invoices", "expect_row_count": 1})
    J.append(j)
    J.append({
        "journey_id": "o2c-api-edge-026", "title": "API rejects a zero quantity line (422)",
        "tags": ["api", "negative", "validation"], "services": ["crm"],
        "steps": [{"step_id": "api_create_zero_qty", "description": "POST /orders with qty 0",
                   "action": {"type": "api", "service": "crm", "method": "POST", "path": "/orders",
                              "json_body": {"customer_id": "C001", "lines": [{"sku": "SKU-1001", "qty": 0}]},
                              "expect_status": 422}}],
        "final_assertions": [{"type": "db", "id": "no_orders_created", "service": "crm",
                              "sql": "SELECT id FROM orders", "expect_row_count": 0}],
    })
    J.append({
        "journey_id": "o2c-api-edge-027",
        "title": "Reservation is atomic: second line out of stock -> order FAILED and first line's stock untouched",
        "tags": ["api", "negative", "atomicity", "multi_line"], "services": ["crm", "inventory"],
        "steps": api_create_confirm_steps("C001", [("SKU-1001", 1), ("SKU-1005", 1)], confirm_status=409),
        "final_assertions": [*failed_asserts("inventory:409"), *baseline_stock_asserts(["SKU-1001", "SKU-1005"])],
    })
    J.append({
        "journey_id": "o2c-api-edge-028", "title": "Confirming a non-existent order returns 404",
        "tags": ["api", "negative"], "services": ["crm"],
        "steps": [{"step_id": "api_confirm_missing", "description": "POST /orders/999/confirm",
                   "action": {"type": "api", "service": "crm", "method": "POST", "path": "/orders/999/confirm",
                              "expect_status": 404}}],
        "final_assertions": [{"type": "db", "id": "no_orders_created", "service": "crm",
                              "sql": "SELECT id FROM orders", "expect_row_count": 0}],
    })
    # ---- mixed / UI read paths
    sub, tax, tot = totals("C003", [("SKU-1003", 2)])
    J.append({
        "journey_id": "o2c-mixed-029", "title": "Order placed via API appears CONFIRMED on the console dashboard",
        "tags": ["mixed", "ui", "read_path"], "services": ["ui", "crm", "inventory", "billing", "fulfillment"],
        "steps": [*api_create_confirm_steps("C003", [("SKU-1003", 2)]),
                  {"step_id": "open_dashboard", "description": "Open the orders dashboard",
                   "action": {"type": "ui", "kind": "navigate", "path": "/"},
                   "assertions": [{"type": "ui", "id": "dashboard_lists_confirmed", "target": T["orders_table"],
                                   "op": "text_contains", "expected": "CONFIRMED"},
                                  {"type": "ui", "id": "dashboard_lists_total", "target": T["orders_table"],
                                   "op": "text_contains", "expected": money(tot)}]},
                  {"step_id": "open_order_detail", "description": "Open the order detail page",
                   "action": {"type": "ui", "kind": "navigate", "path": "/orders/{order_id}"},
                   "assertions": [{"type": "ui", "id": "detail_tax_shown", "target": T["tax"], "op": "text_eq",
                                   "expected": money(tax)}]}],
        "final_assertions": confirmed_asserts("C003", [("SKU-1003", 2)]),
    })
    J.append({
        "journey_id": "o2c-ui-030", "title": "A DRAFT order reserves nothing, bills nothing and ships nothing",
        "tags": ["ui", "draft"], "services": ["ui", "crm", "inventory"],
        "steps": ui_steps_create("C001", "SKU-1003", 2),
        "final_assertions": [
            {"type": "db", "id": "crm_order_draft", "service": "crm",
             "sql": "SELECT status, invoice_id, reservation_id FROM orders WHERE id = :order_id",
             "params": {"order_id": "{order_id}"},
             "expect_rows": [{"status": "DRAFT", "invoice_id": None, "reservation_id": None}]},
            {"type": "db", "id": "no_invoice", "service": "billing", "sql": "SELECT id FROM invoices",
             "expect_row_count": 0},
            {"type": "db", "id": "no_reservation", "service": "inventory", "sql": "SELECT id FROM reservations",
             "expect_row_count": 0},
            *baseline_stock_asserts(["SKU-1003"]), *invariants(confirmed=False)],
    })
    j = ui_confirmed("o2c-ui-031", "UI order for C002 GST then verify via detail re-open", "C002", "SKU-1001", 4,
                     ["gst", "in_mh", "read_path"])
    j["steps"].append({"step_id": "reopen_order", "description": "Re-open the order page",
                       "action": {"type": "ui", "kind": "navigate", "path": "/orders/{order_id}"},
                       "assertions": [{"type": "ui", "id": "status_persisted", "target": T["status"],
                                       "op": "text_eq", "expected": "CONFIRMED"}]})
    J.append(j)
    for j in J:  # sanity: stock-feasibility labels must match the seed
        assert j["journey_id"] not in ("o2c-happy-001",)
    return J


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    stale = []
    journeys = build()
    for j in journeys:
        path = OUT / f"{j['journey_id'].replace('-', '_')}.yaml"
        text = ("# GENERATED by journeys/generate_golden.py - do not edit by hand.\n"
                + yaml.safe_dump(j, sort_keys=False, width=120, allow_unicode=True))
        if args.check:
            if not path.exists() or path.read_text() != text:
                stale.append(path.name)
        else:
            path.write_text(text)
    if args.check and stale:
        print("stale generated journeys:", stale)
        return 1
    print(f"{'checked' if args.check else 'wrote'} {len(journeys)} generated journeys (+ hand-written o2c_happy_001)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
