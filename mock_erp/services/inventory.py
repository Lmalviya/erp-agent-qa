"""Inventory / Warehouse service: product catalogue, stock levels, reservations."""
from __future__ import annotations

from fastapi import HTTPException
from pydantic import BaseModel, Field

from mock_erp.common.service import create_service

app, ctx = create_service("inventory", "Mock ERP - Inventory / Warehouse")


class ReservationLine(BaseModel):
    sku: str
    qty: int = Field(gt=0)


class ReservationRequest(BaseModel):
    order_id: int
    lines: list[ReservationLine] = Field(min_length=1)


@app.get("/products")
def list_products():
    return ctx.db.query("SELECT * FROM products ORDER BY sku")


@app.get("/products/{sku}")
def get_product(sku: str):
    rows = ctx.db.query("SELECT * FROM products WHERE sku = ?", (sku,))
    if not rows:
        raise LookupError(f"unknown sku {sku}")
    return rows[0]


@app.post("/reservations", status_code=201)
def create_reservation(req: ReservationRequest):
    with ctx.db.tx() as conn:
        for line in req.lines:
            row = conn.execute("SELECT stock_on_hand FROM products WHERE sku = ?", (line.sku,)).fetchone()
            if row is None:
                ctx.log.warning("reservation rejected: unknown sku", extra={"fields": {"sku": line.sku, "order_id": req.order_id}})
                raise HTTPException(status_code=422, detail=f"unknown sku {line.sku}")
            if row["stock_on_hand"] < line.qty:
                ctx.log.warning("reservation rejected: insufficient stock",
                                extra={"fields": {"sku": line.sku, "requested": line.qty, "available": row["stock_on_hand"]}})
                raise HTTPException(status_code=409, detail=f"insufficient stock for {line.sku}")
        cur = conn.execute("INSERT INTO reservations (order_id, status) VALUES (?, 'RESERVED')", (req.order_id,))
        reservation_id = cur.lastrowid
        for line in req.lines:
            if not ctx.faults.active("logic.inventory_stock_not_decremented"):  # injected bug skips this
                conn.execute("UPDATE products SET stock_on_hand = stock_on_hand - ? WHERE sku = ?", (line.qty, line.sku))
            conn.execute("INSERT INTO reservation_lines (reservation_id, sku, qty) VALUES (?, ?, ?)",
                         (reservation_id, line.sku, line.qty))
    ctx.log.info("stock reserved", extra={"fields": {"order_id": req.order_id, "reservation_id": reservation_id}})
    return {"reservation_id": reservation_id, "order_id": req.order_id, "status": "RESERVED"}


@app.post("/reservations/{reservation_id}/release")
def release_reservation(reservation_id: int):
    """Compensating action used by the CRM saga when a later step fails."""
    with ctx.db.tx() as conn:
        res = conn.execute("SELECT status FROM reservations WHERE id = ?", (reservation_id,)).fetchone()
        if res is None:
            raise LookupError(f"unknown reservation {reservation_id}")
        if res["status"] == "RESERVED":
            for line in conn.execute("SELECT sku, qty FROM reservation_lines WHERE reservation_id = ?", (reservation_id,)).fetchall():
                conn.execute("UPDATE products SET stock_on_hand = stock_on_hand + ? WHERE sku = ?", (line["qty"], line["sku"]))
            conn.execute("UPDATE reservations SET status = 'RELEASED' WHERE id = ?", (reservation_id,))
    ctx.log.info("reservation released", extra={"fields": {"reservation_id": reservation_id}})
    return {"reservation_id": reservation_id, "status": "RELEASED"}
