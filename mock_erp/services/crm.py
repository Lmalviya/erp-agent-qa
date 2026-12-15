"""CRM / Order service: customers, sales orders, and the O2C confirmation saga.

Confirmation is an orchestrated saga (ADR-001): CRM calls Inventory (reserve),
then Billing (invoice), then Fulfillment (ship + notify). On a downstream
failure it runs compensations (release stock) and marks the order FAILED with
the failing step recorded, so the failure is visible in both DB state and the
trace.
"""
from __future__ import annotations

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field

from mock_erp.common.service import create_service
from mock_erp.common.telemetry import traced_request

app, ctx = create_service("crm", "Mock ERP - CRM / Order")


class OrderLineIn(BaseModel):
    sku: str
    qty: int = Field(gt=0)


class OrderIn(BaseModel):
    customer_id: str
    lines: list[OrderLineIn] = Field(min_length=1)


def _order_view(order_id: int) -> dict:
    rows = ctx.db.query("SELECT * FROM orders WHERE id = ?", (order_id,))
    if not rows:
        raise LookupError(f"unknown order {order_id}")
    order = rows[0]
    order["lines"] = ctx.db.query(
        "SELECT sku, qty, unit_price_cents FROM order_lines WHERE order_id = ? ORDER BY id", (order_id,))
    order["customer"] = ctx.db.query("SELECT * FROM customers WHERE id = ?", (order["customer_id"],))[0]
    return order


@app.get("/customers")
def list_customers():
    return ctx.db.query("SELECT * FROM customers ORDER BY id")


@app.get("/orders")
def list_orders():
    return ctx.db.query("SELECT * FROM orders ORDER BY id")


@app.get("/orders/{order_id}")
def get_order(order_id: int):
    return _order_view(order_id)


@app.post("/orders", status_code=201)
def create_order(req: OrderIn):
    if not ctx.db.query("SELECT 1 FROM customers WHERE id = ?", (req.customer_id,)):
        raise HTTPException(status_code=422, detail=f"unknown customer {req.customer_id}")
    priced: list[tuple[str, int, int]] = []
    for line in req.lines:
        resp = traced_request("inventory", "GET", f"{ctx.peer_url('inventory')}/products/{line.sku}")
        if resp.status_code == 404:
            raise HTTPException(status_code=422, detail=f"unknown sku {line.sku}")
        resp.raise_for_status()
        priced.append((line.sku, line.qty, resp.json()["unit_price_cents"]))
    with ctx.db.tx() as conn:
        cur = conn.execute("INSERT INTO orders (customer_id, status) VALUES (?, 'DRAFT')", (req.customer_id,))
        order_id = cur.lastrowid
        for sku, qty, price in priced:
            conn.execute("INSERT INTO order_lines (order_id, sku, qty, unit_price_cents) VALUES (?, ?, ?, ?)",
                         (order_id, sku, qty, price))
    ctx.log.info("order created", extra={"fields": {"order_id": order_id, "customer_id": req.customer_id}})
    return _order_view(order_id)


def _fail(order_id: int, reason: str, reservation_id: int | None) -> None:
    if reservation_id is not None:
        traced_request("inventory", "POST", f"{ctx.peer_url('inventory')}/reservations/{reservation_id}/release")
    with ctx.db.tx() as conn:
        conn.execute("UPDATE orders SET status = 'FAILED', failure_reason = ? WHERE id = ?", (reason, order_id))
    ctx.log.error("order confirmation failed", extra={"fields": {"order_id": order_id, "reason": reason}})


def _detail(resp: httpx.Response) -> str:
    try:
        return str(resp.json().get("detail", resp.text))
    except ValueError:
        return resp.text[:200]


@app.post("/orders/{order_id}/confirm")
def confirm_order(order_id: int):
    order = _order_view(order_id)
    if order["status"] != "DRAFT":
        raise HTTPException(status_code=409, detail=f"order {order_id} is {order['status']}, expected DRAFT")
    lines = order["lines"]
    customer = order["customer"]

    # 1) Inventory: reserve stock
    r = traced_request("inventory", "POST", f"{ctx.peer_url('inventory')}/reservations",
                       json_body={"order_id": order_id, "lines": [{"sku": l["sku"], "qty": l["qty"]} for l in lines]})
    if r.status_code != 201:
        _fail(order_id, f"inventory:{r.status_code}:{_detail(r)}", None)
        raise HTTPException(status_code=502 if r.status_code >= 500 else 409, detail=f"inventory: {_detail(r)}")
    reservation_id = r.json()["reservation_id"]

    # 2) Billing: tax + invoice
    b = traced_request("billing", "POST", f"{ctx.peer_url('billing')}/invoices",
                       json_body={"order_id": order_id, "customer_id": customer["id"],
                                  "region": customer["tax_region"], "lines": lines})
    if b.status_code != 201:
        _fail(order_id, f"billing:{b.status_code}:{_detail(b)}", reservation_id)
        raise HTTPException(status_code=502, detail=f"billing: {_detail(b)}")
    invoice = b.json()

    # Tolerant reader: billing's tax key was renamed in a coordinated release (api.billing_tax_field_renamed).
    tax_cents = invoice["tax_amt"] if "tax_amt" in invoice else invoice["gst_total"]

    # 3) Fulfillment: shipment + notification event
    shipment_req = {"order_id": order_id, "invoice_id": invoice["invoice_id"],
                    "customer_id": customer["id"], "customer_email": customer["email"]}
    if ctx.faults.active("logic.crm_drops_customer_email"):
        shipment_req.pop("customer_email")  # BUG (injected): field dropped from payload
    f = traced_request("fulfillment", "POST", f"{ctx.peer_url('fulfillment')}/shipments", json_body=shipment_req)
    if f.status_code != 201:
        _fail(order_id, f"fulfillment:{f.status_code}:{_detail(f)}", reservation_id)
        raise HTTPException(status_code=502, detail=f"fulfillment: {_detail(f)}")
    shipment = f.json()

    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE orders SET status = 'CONFIRMED', subtotal_cents = ?, tax_cents = ?, total_cents = ?, "
            "invoice_id = ?, reservation_id = ?, shipment_id = ? WHERE id = ?",
            (invoice["subtotal"], tax_cents, invoice["total"], invoice["invoice_id"],
             reservation_id, shipment["shipment_id"], order_id),
        )
    ctx.log.info("order confirmed", extra={"fields": {"order_id": order_id, "invoice_id": invoice["invoice_id"]}})
    return _order_view(order_id)
