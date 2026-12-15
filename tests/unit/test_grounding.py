"""Unit tests for M3 Tier-1 scoring, Tier-2 availability and API field healing (no browser)."""
from __future__ import annotations

import pytest

from erp_qa.core.schemas import ElementTarget
from erp_qa.grounding.schema_heal import ContractStore
from erp_qa.grounding.scoring import confidence, score_candidates, target_role, tokens
from erp_qa.grounding.tier2 import ClaudeTier2, NullTier2


def cand(idx, tag="button", role="button", id="", text="", label="", aria="", testid="", context="", **kw):
    base = dict(idx=idx, tag=tag, id=id, name="", type="", testid=testid, field="", role=role, aria_label=aria,
                label=label, text=text, placeholder="", title="", context=context, visible=True, reveal=None,
                reveal_text="", disabled=False)
    base.update(kw)
    return base


def test_tokens_normalise_abbreviations_and_case():
    assert tokens("#create-order-btn") >= {"create", "order", "button"}
    assert "quantity" in tokens("qtyInput")


def test_role_from_head_noun_only():
    assert target_role(ElementTarget(intent="Customer dropdown", selector="#x"), "select") == "combobox"
    assert target_role(ElementTarget(intent="Order number in heading", selector="#x"), "read") is None


def test_renamed_button_beats_similarly_named_link():
    # A link sharing words ("Sales Order") must lose to the only submit-like button.
    t = ElementTarget(intent="Create order button", selector="#create-order-btn", role="button",
                      name="Create Order", text="Create Order")
    cands = [cand(0, tag="a", role="link", id="nav-new-order", text="New Sales Order", testid="nav-new-order"),
             cand(1, id="submit-order-btn", text="Place Sales Order", testid="submit-order")]
    ranked = score_candidates(t, "click", cands)
    assert ranked[0].cand["idx"] == 1


def test_value_text_is_not_a_name_for_read_targets():
    # The heading *contains* the order number; the span with the matching id must win.
    t = ElementTarget(intent="Order number in heading", selector="#order-id")
    cands = [cand(0, tag="h1", role="heading", id="page-title", text="Sales Order 1"),
             cand(1, tag="span", role="", id="order-id", text="1", testid="order-id")]
    assert score_candidates(t, "read", cands)[0].cand["idx"] == 1


def test_kind_filters_roles():
    t = ElementTarget(intent="Quantity input", selector="#qty", role="spinbutton", name="Quantity")
    cands = [cand(0, role="button", text="Quantity"), cand(1, tag="input", role="spinbutton", label="Quantity")]
    ranked = score_candidates(t, "fill", cands)
    assert [r.cand["idx"] for r in ranked] == [1]


def test_confidence_penalises_ambiguity():
    t = ElementTarget(intent="Save button", selector="#save", role="button", name="Save")
    cands = [cand(0, text="Save"), cand(1, text="Save")]
    conf, margin = confidence(score_candidates(t, "click", cands), min_margin=0.15)
    assert margin == 0 and conf == 0


def test_tier2_unavailable_without_credentials(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_FEDERATION_RULE_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    ok, why = ClaudeTier2().available()
    assert not ok and ("credentials" in why or "SDK" in why)
    assert NullTier2().available()[0] is False


# --------------------------------------------------------------------------- API field healing
def _learned_store():
    cs = ContractStore()
    cs.learning = True
    cs.lookup("billing", "/invoices?order_id={order_id}", "0.tax_amt",
              [{"id": 1, "tax_amt": 675, "total": 4425, "status": "ISSUED"}])
    cs.learning = False
    return cs


def test_unique_same_type_new_key_is_remapped():
    cs = _learned_store()
    v, healed = cs.lookup("billing", "/invoices?order_id={order_id}", "0.tax_amt",
                          [{"id": 1, "gst_total": 675, "total": 4425, "status": "ISSUED"}])
    assert v == 675 and healed == "api_field:tax_amt->gst_total"
    assert cs.drain()[0].method == "field_remap"


def test_remap_returns_value_verbatim_so_wrong_values_still_fail():
    cs = _learned_store()
    v, _ = cs.lookup("billing", "/invoices", "0.tax_amt", [{"id": 1, "gst_total": 450, "total": 4200, "status": "ISSUED"}])
    assert v == 450  # the strict comparison against 675 happens in AssertionEngine


@pytest.mark.parametrize("body", [
    [{"id": 1, "gst_total": 675, "vat_total": 0, "total": 4425, "status": "ISSUED"}],  # two candidates
    [{"id": 1, "currency": "INR", "total": 4425, "status": "ISSUED"}],                  # type mismatch
    [{"id": 1, "total": 4425, "status": "ISSUED"}],                                     # nothing new
])
def test_ambiguous_or_untyped_drift_stays_inconclusive(body):
    cs = _learned_store()
    with pytest.raises(KeyError):
        cs.lookup("billing", "/invoices", "0.tax_amt", body)


def test_no_contract_no_heal():
    with pytest.raises(KeyError):
        ContractStore().lookup("billing", "/invoices", "0.tax_amt", [{"gst_total": 1}])
