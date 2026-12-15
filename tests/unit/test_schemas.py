from pathlib import Path

import pytest
from pydantic import ValidationError

from erp_qa.core.schemas import (
    DBAssertion, EvidencePointer, Journey, RCAVerdict, TelemetrySpan, UIAction,
)
from erp_qa.journeys.loader import load_journeys

REPO = Path(__file__).resolve().parents[2]


def test_golden_journeys_validate():
    journeys = load_journeys(REPO / "journeys" / "golden")
    assert journeys and all(isinstance(j, Journey) for j in journeys)


def test_navigate_requires_path():
    with pytest.raises(ValidationError):
        UIAction(kind="navigate")


def test_click_requires_target():
    with pytest.raises(ValidationError):
        UIAction(kind="click")


def test_db_assertion_must_be_read_only():
    with pytest.raises(ValidationError):
        DBAssertion(id="x", service="crm", sql="DELETE FROM orders", expect_row_count=0)


def test_unknown_fields_rejected():
    with pytest.raises(ValidationError):
        UIAction(kind="navigate", path="/", selector_typo="#x")


def test_duplicate_step_ids_rejected():
    step = {"step_id": "a", "description": "d", "action": {"type": "ui", "kind": "navigate", "path": "/"}}
    with pytest.raises(ValidationError):
        Journey(journey_id="j-1", title="t", services=["ui"], steps=[step, step])


def _span(span_id: str) -> TelemetrySpan:
    return TelemetrySpan(trace_id="a" * 32, span_id=span_id, name="n", service="erp-billing", kind="SERVER",
                         start_ns=0, end_ns=1, status_code="ERROR")


def test_rca_verdict_requires_evidence_when_classified():
    with pytest.raises(ValidationError):
        RCAVerdict(run_id="r", journey_id="j", suspected_service="billing", ranked_services=["billing"],
                   fault_category="logic_bug", confidence=0.9, summary="s", produced_by="test")


def test_rca_verdict_suspect_must_be_ranked_first():
    with pytest.raises(ValidationError):
        RCAVerdict(run_id="r", journey_id="j", suspected_service="billing", ranked_services=["crm", "billing"],
                   fault_category="unknown", confidence=0.1, summary="s", produced_by="test")


def test_rca_evidence_validation_flags_hallucinated_span_ids():
    v = RCAVerdict(run_id="r", journey_id="j", suspected_service="billing", ranked_services=["billing"],
                   fault_category="logic_bug", confidence=0.9, summary="s", produced_by="test",
                   evidence=[EvidencePointer(kind="span", ref="1" * 16, quote="x"),
                             EvidencePointer(kind="span", ref="f" * 16, quote="y")])
    assert v.validate_evidence([_span("1" * 16)]) == ["f" * 16]
