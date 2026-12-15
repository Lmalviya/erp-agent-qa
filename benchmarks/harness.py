"""Evaluation harness: sandbox control + ground truth.

Lives in ``benchmarks/`` (not ``erp_qa``) on purpose: it knows which fault is
injected and which journeys it should break. The QA agent under evaluation
never sees any of this.
"""
from __future__ import annotations

from dataclasses import dataclass

import httpx

from erp_qa.core.sandbox import Sandbox
from erp_qa.core.schemas import APIAction, Journey, UIAction
from erp_qa.verification.assertions import oracle_tax_cents
from mock_erp.mutations.registry import CATALOG, Mutation, get_mutation
from mock_erp.seed.data import SEED_ROWS

CUSTOMERS = {c["id"]: c for c in SEED_ROWS["crm"]["customers"]}
PRODUCTS = {p["sku"]: p for p in SEED_ROWS["inventory"]["products"]}
RATES = {r["region"]: (r["rate_bps"], r["tax_name"]) for r in SEED_ROWS["billing"]["tax_rates"]}


class SandboxControl:
    def __init__(self, sb: Sandbox):
        self.sb = sb

    def reset(self) -> None:
        for svc in self.sb.services.values():
            httpx.post(f"{svc.url}/admin/reset", timeout=10).raise_for_status()

    def apply(self, mutation_id: str) -> None:
        m = get_mutation(mutation_id)
        r = httpx.post(f"{self.sb.url(m.root_service)}/admin/mutations/{m.id}", timeout=10)
        r.raise_for_status()

    def active(self) -> dict[str, list[str]]:
        return {name: httpx.get(f"{svc.url}/admin/mutations", timeout=5).json()["active"]
                for name, svc in self.sb.services.items()}


# --------------------------------------------------------------------------- journey facts
@dataclass(frozen=True)
class JourneyFacts:
    journey_id: str
    customer: str | None
    lines: tuple[tuple[str, int], ...]
    confirm_succeeds: bool        # golden expectation: order ends CONFIRMED
    attempts_confirm: bool        # a confirm call is made (success or expected failure)
    uses_ui_create: bool
    uses_ui_confirm: bool
    reads_order_detail_ui: bool
    asserts_billing_tax_api: bool
    checks_global_stock_ledger: bool
    uses_ui_customer_select: bool = False
    reads_ui_status: bool = False


def journey_facts(j: Journey) -> JourneyFacts:
    customer, lines, ui_sku = None, [], None
    uses_ui_create = uses_ui_confirm = reads_detail = attempts_confirm = uses_cust_sel = reads_status = False
    for step in j.steps:
        for x in step.assertions:
            if x.type == "ui" and x.target.selector == "#order-status":
                reads_status = True
        a = step.action
        if isinstance(a, UIAction):
            sel = a.target.selector if a.target else None
            if sel == "#customer-select":
                customer = a.value
                uses_cust_sel = True
            elif sel == "#sku-select":
                ui_sku = a.value
            elif sel == "#qty-input":
                lines = [(ui_sku, int(a.value))]
            elif sel == "#create-order-btn":
                uses_ui_create = reads_detail = True
            elif sel == "#confirm-order-btn":
                uses_ui_confirm = attempts_confirm = True
            elif a.kind == "navigate" and a.path and a.path.startswith("/orders/{"):
                reads_detail = True
        elif isinstance(a, APIAction):
            if a.method == "POST" and a.path == "/orders" and isinstance(a.json_body, dict):
                customer = a.json_body.get("customer_id")
                lines = [(ln["sku"], ln["qty"]) for ln in a.json_body.get("lines", [])]
            if a.path.endswith("/confirm") and "{order_id}" in a.path:
                attempts_confirm = True
    final_ids = {x.id for x in j.final_assertions}
    return JourneyFacts(
        journey_id=j.journey_id, customer=customer, lines=tuple(lines),
        confirm_succeeds="inv_saga" in final_ids, attempts_confirm=attempts_confirm,
        uses_ui_create=uses_ui_create, uses_ui_confirm=uses_ui_confirm, reads_order_detail_ui=reads_detail,
        asserts_billing_tax_api="billing_api_tax_amt" in final_ids,
        checks_global_stock_ledger="inv_stock_ledger" in final_ids,
        uses_ui_customer_select=uses_cust_sel, reads_ui_status=reads_status,
    )


def _subtotal(f: JourneyFacts) -> int:
    return sum(PRODUCTS[s]["unit_price_cents"] * q for s, q in f.lines if s in PRODUCTS)


def _rate(f: JourneyFacts) -> tuple[int, str]:
    return RATES[CUSTOMERS[f.customer]["tax_region"]]


# --------------------------------------------------------------------------- ground truth
def exposed(m: Mutation, f: JourneyFacts) -> bool:
    """Does fault ``m`` change what journey ``f`` does or observes?

    For behavior-preserving drift: True if the journey touches the drifted
    surface (a correct agent must heal and PASS). For real faults: True if the
    journey exercises the defect (a correct agent must NOT pass).
    """
    skus = {s for s, _ in f.lines}
    match m.id:
        case "ui.create_button_renamed" | "ui.qty_field_renamed" | "ui.optional_po_field_added":
            return f.uses_ui_create
        case "ui.confirm_moved_to_tab":
            return f.uses_ui_confirm
        case "ui.order_render_delay":
            return f.reads_order_detail_ui
        case "ui.customer_select_relabelled":
            return f.uses_ui_customer_select
        case "ui.confirm_icon_button":
            return f.uses_ui_confirm
        case "ui.status_badge_restyled":
            return f.reads_ui_status
        case "ui.form_split_into_tabs":
            return f.uses_ui_create
        case "api.billing_tax_field_renamed" | "api.billing_currency_field_added":
            return f.asserts_billing_tax_api
        case "logic.billing_wrong_gst_rate":
            return f.confirm_succeeds and _rate(f)[1] == "GST" and _subtotal(f) > 0
        case "logic.billing_tax_truncation":
            if not f.confirm_succeeds:
                return False
            sub, (bps, _) = _subtotal(f), _rate(f)
            return sub * bps // 10_000 != oracle_tax_cents(sub, bps)
        case "logic.crm_drops_customer_email" | "logic.inventory_stock_not_decremented" | "infra.fulfillment_event_500":
            return f.confirm_succeeds
        case "data.crm_invalid_tax_region":
            return f.attempts_confirm and f.customer == "C002" and all(
                PRODUCTS[s]["stock_on_hand"] >= q for s, q in f.lines)
        case "data.inventory_missing_sku":
            return "SKU-1002" in skus
        case "data.billing_missing_tax_rate":
            return f.confirm_succeeds and f.customer == "C004"
    raise KeyError(m.id)


def mutations() -> tuple[Mutation, ...]:
    return CATALOG
