"""Billing / Tax service: tax determination and invoice issuance."""
from __future__ import annotations

from fastapi import HTTPException
from pydantic import BaseModel, Field

from mock_erp.common.service import create_service

app, ctx = create_service("billing", "Mock ERP - Billing / Tax")


class InvoiceLine(BaseModel):
    sku: str
    qty: int = Field(gt=0)
    unit_price_cents: int = Field(ge=0)


class InvoiceRequest(BaseModel):
    order_id: int
    customer_id: str
    region: str
    lines: list[InvoiceLine] = Field(min_length=1)


def compute_tax_cents(subtotal_cents: int, rate_bps: int) -> int:
    """Round-half-up on integer minor units: tax = subtotal * bps / 10_000."""
    return (subtotal_cents * rate_bps + 5_000) // 10_000


def _invoice_view(conn, invoice_id: int) -> dict:
    inv = dict(conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone())
    lines = [dict(r) for r in conn.execute(
        "SELECT sku, qty, unit_price_cents, line_total_cents FROM invoice_lines WHERE invoice_id = ? ORDER BY id",
        (invoice_id,)).fetchall()]
    return {
        "invoice_id": inv["id"],
        "order_id": inv["order_id"],
        "customer_id": inv["customer_id"],
        "region": inv["region"],
        "subtotal": inv["subtotal_cents"],
        "tax_amt": inv["tax_amt_cents"],
        "total": inv["total_cents"],
        "status": inv["status"],
        "lines": lines,
    }


@app.get("/tax-rates/{region}")
def get_tax_rate(region: str):
    rows = ctx.db.query("SELECT * FROM tax_rates WHERE region = ?", (region,))
    if not rows:
        raise LookupError(f"unknown tax region {region}")
    return rows[0]


@app.post("/invoices", status_code=201)
def create_invoice(req: InvoiceRequest):
    with ctx.db.tx() as conn:
        rate = conn.execute("SELECT rate_bps FROM tax_rates WHERE region = ?", (req.region,)).fetchone()
        if rate is None:
            ctx.log.warning("invoice rejected: unknown tax region", extra={"fields": {"region": req.region, "order_id": req.order_id}})
            raise HTTPException(status_code=422, detail=f"unknown tax region {req.region}")
        subtotal = sum(line.qty * line.unit_price_cents for line in req.lines)
        tax = compute_tax_cents(subtotal, rate["rate_bps"])
        cur = conn.execute(
            "INSERT INTO invoices (order_id, customer_id, region, subtotal_cents, tax_amt_cents, total_cents, status) "
            "VALUES (?, ?, ?, ?, ?, ?, 'ISSUED')",
            (req.order_id, req.customer_id, req.region, subtotal, tax, subtotal + tax),
        )
        invoice_id = cur.lastrowid
        for line in req.lines:
            conn.execute(
                "INSERT INTO invoice_lines (invoice_id, sku, qty, unit_price_cents, line_total_cents) VALUES (?, ?, ?, ?, ?)",
                (invoice_id, line.sku, line.qty, line.unit_price_cents, line.qty * line.unit_price_cents),
            )
        view = _invoice_view(conn, invoice_id)
    ctx.log.info("invoice issued", extra={"fields": {"order_id": req.order_id, "invoice_id": invoice_id, "tax_amt": tax}})
    return view


@app.get("/invoices")
def find_invoices(order_id: int):
    rows = ctx.db.query("SELECT id FROM invoices WHERE order_id = ?", (order_id,))
    with ctx.db.tx() as conn:
        return [_invoice_view(conn, r["id"]) for r in rows]


@app.get("/invoices/{invoice_id}")
def get_invoice(invoice_id: int):
    with ctx.db.tx() as conn:
        if conn.execute("SELECT 1 FROM invoices WHERE id = ?", (invoice_id,)).fetchone() is None:
            raise LookupError(f"unknown invoice {invoice_id}")
        return _invoice_view(conn, invoice_id)
