"""Unit tests for the M3 impact agent (static map, manifests, scoring, tie-aware metrics)."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from erp_qa.impact.coverage import JourneyCoverage
from erp_qa.impact.impact_agent import ImpactAgent, expected_recall_at_k, random_recall_at_k
from erp_qa.impact.manifest import ChangeManifest, CodeChange, DataChange, TemplateChange
from erp_qa.impact.process_graph import ProcessGraph
from erp_qa.impact.static_map import analyse, default_modules

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def maps():
    return analyse(default_modules(REPO))


def test_static_route_map_and_call_graph(maps):
    assert maps["billing"].routes["POST /invoices"] == "create_invoice"
    assert maps["billing"].routes_reaching("_invoice_view") == {
        "POST /invoices", "GET /invoices", "GET /invoices/{invoice_id}"}
    assert maps["billing"].routes_reaching("_effective_tax_cents") == {"POST /invoices"}
    assert maps["ui"].routes_rendering("new_order.html") == {"GET /orders/new"}


def test_manifests_are_mechanical_diffs():
    from benchmarks.change_manifests import manifest_for
    from mock_erp.mutations.registry import get_mutation
    gst = manifest_for(get_mutation("logic.billing_wrong_gst_rate"))
    assert [c.function for c in gst.code] == ["_effective_tax_cents"] and "GST" in gst.code[0].identifiers
    assert all("logic" not in i for i in gst.code[0].identifiers)  # the flag label never leaks
    btn = manifest_for(get_mutation("ui.create_button_renamed"))
    assert btn.templates[0].file == "new_order.html" and "create-order-btn" in btn.templates[0].element_ids
    sku = manifest_for(get_mutation("data.inventory_missing_sku"))
    assert sku.data[0].table == "products" and sku.data[0].keys == ["SKU-1002"]


def _cov(jid, **kw):
    return JourneyCoverage(journey_id=jid, **kw)


def test_scoring_signals(maps):
    cov = {
        "gst": _cov("gst", routes={"billing POST /invoices"}, services={"billing"}, values={"C001", "IN-KA", "GST"}),
        "vat": _cov("vat", routes={"billing POST /invoices"}, services={"billing"}, values={"C004", "DE", "VAT"}),
        "draft": _cov("draft", routes={"crm POST /orders"}, services={"crm"}, values={"C001"}),
    }
    agent = ImpactAgent(cov, maps)
    m = ChangeManifest(change_id="x", code=[CodeChange(service="billing", file="b.py", function="_effective_tax_cents",
                                                       identifiers=["GST", "tax_name"])])
    ranked = agent.rank(m)
    assert [i.journey_id for i in ranked] == ["gst", "vat", "draft"]
    assert ranked[2].score == 0

    d = ChangeManifest(change_id="y", data=[DataChange(service="billing", table="tax_rates", op="DELETE", keys=["DE"])])
    cov["vat"].row_keys = {"C004", "DE"}
    assert agent.rank(d)[0].journey_id == "vat"

    t = ChangeManifest(change_id="z", templates=[TemplateChange(file="new_order.html", element_ids=["qty-input"])])
    cov["draft"].routes.add("ui GET /orders/new")
    cov["draft"].selector_ids = {"qty-input"}
    assert agent.select(t)[0].journey_id == "draft"


def test_recall_at_k_gives_no_credit_for_tie_order():
    scores = {f"j{i}": 1.0 for i in range(10)}
    assert expected_recall_at_k(scores, {"j0", "j1"}, 5) == pytest.approx(0.5)
    scores["j1"] = 2.0
    assert expected_recall_at_k(scores, {"j0", "j1"}, 5) == pytest.approx((1 + 4 / 9) / 2)
    mu, _ = random_recall_at_k(10, 2, 5, seeds=4000)
    assert mu == pytest.approx(0.5, abs=0.03)


def test_process_graph_downstream():
    g = ProcessGraph({"orders": Counter({("place order", "confirm order"): 10, ("confirm order", "pay order"): 9})})
    assert g.downstream("place order") == {"confirm order", "pay order"}
    assert g.downstream("pay order") == set()
