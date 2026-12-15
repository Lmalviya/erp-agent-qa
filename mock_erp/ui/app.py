"""Operator console (server-rendered HTML, no client JS).

Every element the QA journeys touch carries a stable ``id``, a ``data-testid``,
an accessible name (label / aria-label) and visible text. M1 journeys bind to
``id`` selectors only (the static baseline); the redundant signals are what
the Tier-1 DOM/accessibility grounder will exploit in M3 when ids drift.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from mock_erp.common.service import create_service
from mock_erp.common.telemetry import traced_request

app, ctx = create_service("ui", "Mock ERP - Operator Console")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def fmt_money(cents) -> str:
    if cents is None:
        return "-"
    return f"{cents // 100:,}.{cents % 100:02d}"


templates.env.filters["money"] = fmt_money
templates.env.globals["fault"] = ctx.faults.active  # UI drift mutations are rendered by the templates
RENDER_DELAY_MS = 6000


def _crm(method: str, path: str, **kw):
    return traced_request("crm", method, f"{ctx.peer_url('crm')}{path}", **kw)


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    orders = _crm("GET", "/orders").json()
    return templates.TemplateResponse(request, "dashboard.html", {"orders": orders})


@app.get("/orders/new", response_class=HTMLResponse)
def new_order_form(request: Request, error: str | None = None):
    customers = _crm("GET", "/customers").json()
    products = traced_request("inventory", "GET", f"{ctx.peer_url('inventory')}/products").json()
    return templates.TemplateResponse(request, "new_order.html",
                                      {"customers": customers, "products": products, "error": error})


@app.post("/orders")
def submit_order(customer_id: str = Form(...), sku: str = Form(...), qty: int = Form(...)):
    resp = _crm("POST", "/orders", json_body={"customer_id": customer_id, "lines": [{"sku": sku, "qty": qty}]})
    if resp.status_code != 201:
        detail = resp.json().get("detail", resp.text) if resp.headers.get("content-type", "").startswith("application/json") else resp.text
        return RedirectResponse(f"/orders/new?error={quote(str(detail))}", status_code=303)
    return RedirectResponse(f"/orders/{resp.json()['id']}", status_code=303)


@app.get("/orders/{order_id}", response_class=HTMLResponse)
def order_detail(request: Request, order_id: int, error: str | None = None):
    resp = _crm("GET", f"/orders/{order_id}")
    if resp.status_code == 404:
        return HTMLResponse("<h1>Order not found</h1>", status_code=404)
    return templates.TemplateResponse(request, "order_detail.html",
                                      {"order": resp.json(), "error": error, "render_delay_ms": RENDER_DELAY_MS})


@app.post("/orders/{order_id}/confirm")
def confirm_order(order_id: int):
    resp = _crm("POST", f"/orders/{order_id}/confirm")
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text
        return RedirectResponse(f"/orders/{order_id}?error={quote(str(detail))}", status_code=303)
    return RedirectResponse(f"/orders/{order_id}", status_code=303)
