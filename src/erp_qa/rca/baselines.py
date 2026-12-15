"""Naive RCA baselines the agent is compared against (all deterministic).

They read the same run as the agent but use one obvious heuristic each:

* ``first_error_span``  - service of the earliest error span (what a person
  scanning a trace waterfall top-down would blame first);
* ``most_error_logs``   - service with the most WARNING/ERROR log lines;
* ``assertion_owner``   - service owning the first failed assertion (what a
  plain QA report points at).

The naive *LLM* raw-log baseline lives in :mod:`erp_qa.rca.llm`.
"""
from __future__ import annotations

from collections import Counter

from erp_qa.core.schemas import (
    SERVICES,
    EvidencePointer,
    FaultCategory,
    Journey,
    JourneyRunResult,
    RCAVerdict,
)
from erp_qa.rca.rca_agent import (
    RCAAgent,
    _assertion_quote,
    _log_ev,
    _span_ev,
    _span_quote,
)
from erp_qa.telemetry.otel_client import (
    TraceIndex,
    exception_events,
    http_status,
    service_of,
)


def _v(res: JourneyRunResult, name: str, svc: str | None, cat: FaultCategory, ev: list[EvidencePointer],
       summary: str) -> RCAVerdict:
    if svc not in SERVICES:
        return RCAVerdict(run_id=res.run_id, journey_id=res.journey_id, suspected_service="unknown",
                          ranked_services=[], fault_category="unknown", confidence=0.0, summary=summary,
                          evidence=ev, produced_by=name)
    if not ev:
        cat = "unknown"
    return RCAVerdict(run_id=res.run_id, journey_id=res.journey_id, suspected_service=svc, ranked_services=[svc],
                      fault_category=cat, confidence=1.0, summary=summary, evidence=ev, produced_by=name)


def first_error_span(res: JourneyRunResult, idx: TraceIndex, journey: Journey | None = None) -> RCAVerdict:
    errs = idx.error_spans()
    if not errs:
        return _v(res, "baseline:first_error_span", None, "unknown", [], "no error spans")
    sp = errs[0]
    sc = http_status(sp)
    cat: FaultCategory = "data_fault" if sc is not None and 400 <= sc < 500 and not exception_events(sp) \
        else "infra_error"
    return _v(res, "baseline:first_error_span", service_of(sp), cat, [_span_ev(sp, _span_quote(sp))],
              f"first error span is in {service_of(sp)}")


def most_error_logs(res: JourneyRunResult, idx: TraceIndex, journey: Journey | None = None) -> RCAVerdict:
    logs = idx.logs_at_or_below("WARNING")
    if not logs:
        return _v(res, "baseline:most_error_logs", None, "unknown", [], "no warning/error logs")
    c = Counter(lg.service for lg in logs)
    top = max(c, key=lambda s: (c[s], -SERVICES.index(s) if s in SERVICES else 0))
    ev = [_log_ev(lg) for lg in logs if lg.service == top][:3]
    cat: FaultCategory = "infra_error" if any(lg.level == "ERROR" for lg in logs if lg.service == top) \
        else "data_fault"
    return _v(res, "baseline:most_error_logs", top, cat, ev, f"{top} logged the most warnings/errors")


def assertion_owner(res: JourneyRunResult, idx: TraceIndex, journey: Journey | None = None) -> RCAVerdict:
    owners = RCAAgent._assertion_owners(journey)
    for a in res.failed_assertions:
        svc = owners.get(a.assertion_id) or ("ui" if a.type == "ui" else None)
        if svc:
            cat: FaultCategory = "ui_drift" if a.inconclusive else "logic_bug"
            return _v(res, "baseline:assertion_owner", svc, cat,
                      [EvidencePointer(kind="assertion", ref=a.assertion_id, quote=_assertion_quote(a))],
                      f"first failed assertion checks {svc}")
    return _v(res, "baseline:assertion_owner", None, "unknown", [], "no failed assertion with an owner")


BASELINES = {
    "first_error_span": first_error_span,
    "most_error_logs": most_error_logs,
    "assertion_owner": assertion_owner,
}
