from erp_qa.core.schemas import TelemetrySpan
from erp_qa.telemetry.trace_check import check_spans

T = "b" * 32


def sp(sid, parent, service, kind, name=None):
    return TelemetrySpan(trace_id=T, span_id=sid.rjust(16, "0"), parent_span_id=parent.rjust(16, "0") if parent else None,
                         name=name or f"{service}-{sid}", service=service, kind=kind, start_ns=int(sid, 16),
                         end_ns=int(sid, 16) + 1, status_code="UNSET",
                         run_id="r1", step_id=None if parent is None else "s1")


def good_trace():
    return [
        sp("1", None, "erp-qa-runner", "INTERNAL"),
        sp("2", "1", "erp-qa-runner", "INTERNAL"),
        sp("3", "2", "erp-ui", "SERVER"),
        sp("4", "3", "erp-ui", "CLIENT"),
        sp("5", "4", "erp-crm", "SERVER"),
        sp("6", "5", "erp-crm", "CLIENT"), sp("7", "6", "erp-inventory", "SERVER"),
        sp("8", "5", "erp-crm", "CLIENT"), sp("9", "8", "erp-billing", "SERVER"),
        sp("a", "5", "erp-crm", "CLIENT"), sp("b", "a", "erp-fulfillment", "SERVER"),
    ]


def test_connected_trace_passes():
    spans = good_trace()
    assert check_spans("r1", spans, spans).passed


def test_orphan_fails():
    spans = good_trace() + [sp("c", "ff", "erp-crm", "INTERNAL")]
    res = check_spans("r1", spans, spans)
    assert not res.passed and res.orphan_span_ids


def test_duplicate_server_span_fails():  # regression for FAIL-001
    spans = good_trace() + [sp("d", "2", "erp-ui", "SERVER", name="erp-ui-3")]
    spans[2] = sp("3", "2", "erp-ui", "SERVER", name="erp-ui-3")
    res = check_spans("r1", spans, spans)
    assert not res.passed and res.duplicate_server_span_ids


def test_missing_hop_fails():
    spans = [s for s in good_trace() if s.service != "erp-billing"]
    res = check_spans("r1", spans, spans)
    assert not res.passed and "crm->billing" in res.missing_edges
