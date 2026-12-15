"""Fulfillment / Notification service: shipments and customer notifications."""
from __future__ import annotations

from opentelemetry import trace
from opentelemetry.trace import SpanKind
from pydantic import BaseModel

from mock_erp.common.service import create_service

app, ctx = create_service("fulfillment", "Mock ERP - Fulfillment / Notification")
_tracer = trace.get_tracer("mock_erp.fulfillment")


class ShipmentRequest(BaseModel):
    order_id: int
    invoice_id: int
    customer_id: str
    customer_email: str | None = None  # optional in the contract -> silent data loss if a caller drops it


def _dispatch_notification(conn, order_id: int, recipient: str) -> int:
    """'order_confirmed' event handler. Modelled as a PRODUCER/CONSUMER span pair
    so that M2 can inject failures into the event path without touching HTTP."""
    with _tracer.start_as_current_span("event.publish order_confirmed", kind=SpanKind.PRODUCER,
                                       attributes={"messaging.destination.name": "order_events"}):
        with _tracer.start_as_current_span("event.consume order_confirmed", kind=SpanKind.CONSUMER,
                                           attributes={"messaging.destination.name": "order_events",
                                                       "notification.channel": "email"}):
            if ctx.faults.active("infra.fulfillment_event_500"):
                raise RuntimeError("order_confirmed consumer crashed: notification template store unavailable")
            cur = conn.execute(
                "INSERT INTO notifications (order_id, channel, template, recipient, status) "
                "VALUES (?, 'email', 'order_confirmed', ?, 'SENT')",
                (order_id, recipient or ""),
            )
            return cur.lastrowid


@app.post("/shipments", status_code=201)
def create_shipment(req: ShipmentRequest):
    with ctx.db.tx() as conn:
        cur = conn.execute(
            "INSERT INTO shipments (order_id, invoice_id, customer_id, status) VALUES (?, ?, ?, 'READY_TO_SHIP')",
            (req.order_id, req.invoice_id, req.customer_id),
        )
        shipment_id = cur.lastrowid
        notification_id = _dispatch_notification(conn, req.order_id, req.customer_email)
        if not req.customer_email:
            ctx.log.warning("notification sent without recipient", extra={"fields": {"order_id": req.order_id}})
    ctx.log.info("shipment created", extra={"fields": {"order_id": req.order_id, "shipment_id": shipment_id}})
    return {"shipment_id": shipment_id, "order_id": req.order_id, "status": "READY_TO_SHIP",
            "notification_id": notification_id}


@app.get("/shipments")
def find_shipments(order_id: int):
    return ctx.db.query("SELECT * FROM shipments WHERE order_id = ?", (order_id,))


@app.get("/notifications")
def find_notifications(order_id: int):
    return ctx.db.query("SELECT * FROM notifications WHERE order_id = ?", (order_id,))
