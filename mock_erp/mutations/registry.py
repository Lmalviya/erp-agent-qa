"""Catalog of reversible fault injectors (ground truth for M2-M5 evaluation).

Every mutation is either
* a **code flag**: an in-process switch the target service checks at a named
  hook point (cleared by DELETE /admin/mutations/{id} or /admin/reset), or
* a **data mutation**: a registered SQL apply/revert pair run inside the
  target service's DB (also undone by snapshot restore on /admin/reset).

Ground-truth fields used by the benchmarks (never visible to the QA agent):
* ``group``: the M2 injector family (ui_schema_drift | backend_logic | data_state)
* ``rca_label``: expected RCA fault category (ui_drift | logic_bug | data_fault | infra_error)
* ``root_service``: where the defect lives (not necessarily where the error surfaces)
* ``behavior_preserving``: True if business outcomes are unchanged. For these, a
  correct QA agent should still PASS (heal); for the rest, a correct agent must
  FAIL every journey that exercises the fault (no false pass).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Group = Literal["ui_schema_drift", "backend_logic", "data_state"]
RcaLabel = Literal["ui_drift", "logic_bug", "data_fault", "infra_error"]


@dataclass(frozen=True)
class Mutation:
    id: str
    group: Group
    rca_label: RcaLabel
    root_service: str
    behavior_preserving: bool
    description: str
    apply_sql: tuple[str, ...] = field(default=())
    revert_sql: tuple[str, ...] = field(default=())
    heldout: bool = False  # written AFTER the M3 grounder was frozen (commit f9f9d85); reported separately

    @property
    def is_data(self) -> bool:
        return bool(self.apply_sql)


CATALOG: tuple[Mutation, ...] = (
    # ------------------------------------------------------------------ UI & schema drift
    Mutation("ui.create_button_renamed", "ui_schema_drift", "ui_drift", "ui", True,
             "New-order submit button: id create-order-btn -> submit-order-btn, text 'Create Order' -> 'Place Sales Order'."),
    Mutation("ui.qty_field_renamed", "ui_schema_drift", "ui_drift", "ui", True,
             "Quantity input: id qty-input -> quantity-field, label 'Quantity' -> 'Order quantity' (form field name unchanged)."),
    Mutation("ui.confirm_moved_to_tab", "ui_schema_drift", "ui_drift", "ui", True,
             "Confirm button moved into a collapsed 'More actions' panel; same id, hidden until the panel is opened."),
    Mutation("ui.optional_po_field_added", "ui_schema_drift", "ui_drift", "ui", True,
             "Adds an optional 'PO reference' input to the new-order form (non-breaking drift: tests should survive)."),
    Mutation("ui.order_render_delay", "ui_schema_drift", "ui_drift", "ui", True,
             "Order detail content is inserted client-side 6 s after load (simulated slow render)."),
    Mutation("api.billing_tax_field_renamed", "ui_schema_drift", "ui_drift", "billing", True,
             "Billing invoice JSON key tax_amt -> gst_total (CRM, the internal consumer, ships in lockstep; test contracts drift)."),
    Mutation("api.billing_currency_field_added", "ui_schema_drift", "ui_drift", "billing", True,
             "Billing invoice JSON gains an optional 'currency' key (non-breaking drift)."),
    # ------------------------------------------------------------------ held-out UI drift (M3 overfitting guard)
    Mutation("ui.customer_select_relabelled", "ui_schema_drift", "ui_drift", "ui", True,
             "Customer dropdown relabelled 'Sold-to party' with id client-picker, no test id (form field name unchanged).",
             heldout=True),
    Mutation("ui.confirm_icon_button", "ui_schema_drift", "ui_drift", "ui", True,
             "Confirm button becomes an icon-only button (#btn-approve, aria-label 'Approve order').", heldout=True),
    Mutation("ui.status_badge_restyled", "ui_schema_drift", "ui_drift", "ui", True,
             "Order status rendered as a <mark> badge with no id (data-testid status-pill).", heldout=True),
    Mutation("ui.form_split_into_tabs", "ui_schema_drift", "ui_drift", "ui", True,
             "New-order form split into 'Details' and 'Review & submit' tabs; the create button sits in the hidden tab.",
             heldout=True),
    # ------------------------------------------------------------------ backend & business logic bugs
    Mutation("logic.billing_wrong_gst_rate", "backend_logic", "logic_bug", "billing", False,
             "Billing applies a hard-coded 12% to GST regions instead of the rate table (18%)."),
    Mutation("logic.billing_tax_truncation", "backend_logic", "logic_bug", "billing", False,
             "Billing truncates fractional tax instead of rounding half-up (only visible on .5 cases)."),
    Mutation("logic.crm_drops_customer_email", "backend_logic", "logic_bug", "crm", False,
             "CRM omits customer_email from the shipment request; notification is 'SENT' to an empty recipient."),
    Mutation("logic.inventory_stock_not_decremented", "backend_logic", "logic_bug", "inventory", False,
             "Inventory records the reservation but never decrements stock_on_hand."),
    Mutation("infra.fulfillment_event_500", "backend_logic", "infra_error", "fulfillment", False,
             "The order_confirmed event consumer crashes; POST /shipments returns 500 and the saga compensates."),
    # ------------------------------------------------------------------ test data / state faults
    Mutation("data.crm_invalid_tax_region", "data_state", "data_fault", "crm", False,
             "Customer master data: C002 tax_region set to 'IN-XX' (no tax rate exists); billing rejects the invoice.",
             apply_sql=("UPDATE customers SET tax_region = 'IN-XX' WHERE id = 'C002'",),
             revert_sql=("UPDATE customers SET tax_region = 'IN-MH' WHERE id = 'C002'",)),
    Mutation("data.inventory_missing_sku", "data_state", "data_fault", "inventory", False,
             "Product SKU-1002 deleted from the catalogue (dangling reference for any order/journey using it).",
             apply_sql=("DELETE FROM products WHERE sku = 'SKU-1002'",),
             revert_sql=("INSERT OR REPLACE INTO products (sku, name, unit_price_cents, stock_on_hand, warehouse) "
                         "VALUES ('SKU-1002', 'Hydraulic Hose 1/2in', 4800, 40, 'WH-BLR')",)),
    Mutation("data.billing_missing_tax_rate", "data_state", "data_fault", "billing", False,
             "Tax rate row for region DE deleted from billing reference data.",
             apply_sql=("DELETE FROM tax_rates WHERE region = 'DE'",),
             revert_sql=("INSERT OR REPLACE INTO tax_rates (region, tax_name, rate_bps) VALUES ('DE', 'VAT', 1900)",)),
)

_BY_ID = {m.id: m for m in CATALOG}
assert len(_BY_ID) == len(CATALOG), "duplicate mutation id"


def get_mutation(mutation_id: str) -> Mutation:
    try:
        return _BY_ID[mutation_id]
    except KeyError:
        raise KeyError(f"unknown mutation {mutation_id!r}") from None
