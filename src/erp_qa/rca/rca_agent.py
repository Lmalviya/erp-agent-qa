"""Deterministic, evidence-first root-cause analysis for one failed QA run (M4).

Input : the run's :class:`JourneyRunResult`, its :class:`TraceIndex` (spans +
        logs joined by id), the journey definition (to know which service each
        assertion checks) and, optionally, a :class:`ReferenceDataProbe`.
Output: an :class:`RCAVerdict` whose every evidence pointer names a real span,
        log line, assertion, grounding record or master-data diff.

How it decides (each rule adds weighted *signals*; a signal = service + weight
+ the evidence that justifies it):

1. **Origin errors.** An error span with no erroring descendant is where the
   error started; its callers only propagated it (crm's 502 around billing's
   422). 5xx / exception events at the origin -> ``infra_error`` on that
   service. 4xx at the origin -> ``data_fault``; the rejecting service is a
   suspect, but if the probe finds a master-data row that was deleted or
   changed *to the value the error is about*, the owner of that row is the
   stronger suspect (wrong CRM region vs. missing billing rate).
2. **Silent input loss.** A WARNING that says input was missing/unknown in a
   request that *succeeded* points at whoever sent the request (fulfillment
   "sent without recipient" -> crm, which built the request).
3. **Failed checks.** Conclusive failed DB/API/invariant assertions vote for
   the service that owns the checked data (``logic_bug``). Inconclusive ones
   (field or element absent) and grounding failures vote ``ui_drift`` for the
   service whose contract moved (UI page or API response). When an unexpected
   origin error exists, failed checks are treated as its consequences and
   weigh only ``CONSEQUENCE`` (x0.25): a rejected confirm explains the missing
   invoice, it is not separate evidence against billing.
4. **Master data behind a failure without an error** (added after FAIL-004).
   A failing step whose own input (dropdown value, request field) names a
   master-data row that was deleted/changed, or a failed check on a service
   whose reference rows were deleted/inserted, is a ``data_fault`` of the
   row's owner.

Category = the strongest kind of evidence present, in the order origin error
> failed conclusive check > drift. Nothing here calls a model; the optional LLM
pieces live in :mod:`erp_qa.rca.llm` and are evaluated separately.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from erp_qa.core.schemas import (
    SERVICES,
    AssertionResult,
    EvidencePointer,
    FaultCategory,
    GroundingRecord,
    Journey,
    JourneyRunResult,
    RCAVerdict,
)
from erp_qa.rca.refdata import ReferenceDataProbe, RowDiff
from erp_qa.telemetry.otel_client import (
    RUNNER,
    TraceIndex,
    exception_events,
    http_status,
    is_error_span,
    service_of,
)

# Which service owns the data a named invariant checks.
INVARIANT_OWNER: dict[str, str] = {
    "tax_matches_rate_table": "billing",
    "stock_ledger_consistent": "inventory",
}

# Log wording that says "the input I was given is missing / does not resolve".
INPUT_DEFECT = re.compile(r"\b(without|missing|unknown|not found|no such|invalid|empty|dangling)\b", re.IGNORECASE)
# Data keys quoted in errors: SKU-1002, IN-XX, C002, DE ...
KEY_TOKEN = re.compile(r"\b[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*\b")

W_ORIGIN = 3.0         # service where an error started
W_REFDATA = 4.0        # owner of master data changed to/removing the key an error is about
W_CALLER_INPUT = 2.5   # caller that sent a request with missing input that was silently accepted
W_FAILED_CHECK = 1.0   # per conclusive failed assertion, to the owner of the checked data
W_DRIFT = 2.0          # per inconclusive assertion / unresolved grounding
W_CALLER = 0.5         # caller of an origin-error span (context, never decisive on its own)
CONSEQUENCE = 0.25     # check/drift signals are scaled by this when an unexpected origin error exists:
                       # a rejected request explains the missing downstream data, it is not new evidence


@dataclass
class Signal:
    service: str
    weight: float
    category: FaultCategory
    evidence: list[EvidencePointer]
    why: str


@dataclass
class RCAContext:
    """Everything the evidence validator needs to resolve a verdict's pointers."""
    index: TraceIndex
    result: JourneyRunResult
    diffs: list[RowDiff] = field(default_factory=list)

    @property
    def assertion_ids(self) -> set[str]:
        return ({a.assertion_id for s in self.result.steps for a in s.assertions}
                | {a.assertion_id for a in self.result.final_assertions})

    def grounding_refs(self) -> dict[str, GroundingRecord]:
        out = {}
        for s in self.result.steps:
            for g in s.grounding:
                out[f"grounding:{s.step_id}:{g.selector}"] = g
        for g in self.result.final_grounding:
            out[f"grounding:final:{g.selector}"] = g
        return out


def _span_ev(span, quote: str) -> EvidencePointer:
    return EvidencePointer(kind="span", ref=span.span_id, trace_id=span.trace_id, quote=quote[:2000])


def _span_quote(span) -> str:
    parts = [f"{span.service} {span.kind} {span.name}"]
    sc = http_status(span)
    if sc is not None:
        parts.append(f"http {sc}")
    if span.status_message:
        parts.append(span.status_message)
    for e in exception_events(span)[:1]:
        msg = (e.get("attributes") or {}).get("exception.message")
        if msg and msg not in parts:
            parts.append(str(msg))
    return " | ".join(parts)


def _log_ev(lg) -> EvidencePointer:
    return EvidencePointer(kind="log", ref=lg.ref, trace_id=lg.trace_id, quote=lg.message[:2000])


class RCAAgent:
    name = "rca-deterministic-v2"

    def __init__(self, probe: ReferenceDataProbe | None = None):
        self.probe = probe

    # ------------------------------------------------------------------ public
    def analyse(self, result: JourneyRunResult, index: TraceIndex, journey: Journey | None = None,
                diffs: list[RowDiff] | None = None) -> tuple[RCAVerdict, RCAContext]:
        if diffs is None:
            diffs = self.probe.diffs() if self.probe else []
        ctx = RCAContext(index=index, result=result, diffs=diffs)
        owners = self._assertion_owners(journey)
        origin = self._origin_errors(index, result, diffs)
        used = {e.ref for sig in origin for e in sig.evidence if e.kind == "db_diff"}
        origin += [sig for sig in self._step_input_refdata(result, journey, index, diffs)
                   if not any(e.ref in used for e in sig.evidence if e.kind == "db_diff")]
        checks = self._failed_checks(result, owners, index) + self._refdata_behind_checks(result, owners, diffs)
        if origin:
            for s in checks:
                s.weight *= CONSEQUENCE
                s.why += " (consequence of the error above)"
        signals = origin + self._silent_input_loss(index, diffs) + checks + self._grounding_failures(result, index)
        return self._verdict(result, signals), ctx

    # ------------------------------------------------------------------ rules
    def _origin_errors(self, idx: TraceIndex, res: JourneyRunResult, diffs: list[RowDiff]) -> list[Signal]:
        out: list[Signal] = []
        passed_steps = {s.step_id for s in res.steps if s.status.value == "passed"}
        for span in idx.origin_error_spans():
            if span.step_id in passed_steps:
                continue                     # the journey expected this rejection (negative path) and it passed
            svc = service_of(span)
            sc = http_status(span)
            logs = [lg for lg in idx.logs_by_span.get(span.span_id, []) if lg.level in ("WARNING", "ERROR")]
            ev = [_span_ev(span, _span_quote(span))] + [_log_ev(lg) for lg in logs[:2]]
            if sc is not None and 400 <= sc < 500 and not exception_events(span):
                out.append(Signal(svc, W_ORIGIN, "data_fault", ev, f"{svc} rejected the request ({sc})"))
                keys = self._data_keys(span, idx, res)
                for d in diffs:
                    if any(d.mentions(k) for k in keys):
                        out.append(Signal(d.service, W_REFDATA, "data_fault",
                                          [EvidencePointer(kind="db_diff", ref=d.ref, quote=d.quote)] + ev[:1],
                                          f"{d.service}.{d.table} differs from baseline on the key in the error"))
            else:
                out.append(Signal(svc, W_ORIGIN, "infra_error", ev,
                                  f"{svc} raised {'an exception' if exception_events(span) else f'HTTP {sc}'}"))
            caller = idx.caller_service(span)
            if caller and caller not in (RUNNER, svc):
                out.append(Signal(caller, W_CALLER, out[-1].category, ev[:1], f"{caller} called {svc}"))
        return out

    def _data_keys(self, span, idx: TraceIndex, res: JourneyRunResult) -> set[str]:
        """Values the error is about: string fields of warning/error logs in the
        same trace, and key-like tokens in the error texts."""
        keys: set[str] = set()
        texts = [span.status_message or ""]
        for lg in idx.logs:
            if lg.trace_id == span.trace_id and lg.level in ("WARNING", "ERROR"):
                keys |= {v for v in lg.fields.values() if isinstance(v, str)}
                texts.append(lg.message)
        texts += [s.error for s in res.steps if s.error]
        for t in texts:
            keys |= set(KEY_TOKEN.findall(t))
        return {k for k in keys if len(k) >= 2 and k not in ("HTTP", "POST", "GET", "PUT", "PATCH", "DELETE")}

    def _silent_input_loss(self, idx: TraceIndex, diffs: list[RowDiff]) -> list[Signal]:
        out: list[Signal] = []
        for lg in idx.logs_at_or_below("WARNING"):
            if not INPUT_DEFECT.search(lg.message):
                continue
            span = idx.owning_span(lg)
            if span is None or is_error_span(span):
                continue                     # rejected requests are handled by the origin-error rule
            server = span
            while server is not None and server.kind != "SERVER":
                server = idx.parent(server)
            caller = idx.caller_service(server) if server is not None else None
            if not caller or caller in (RUNNER, lg.service):
                continue
            ev = [_log_ev(lg), _span_ev(server, _span_quote(server))]
            out.append(Signal(caller, W_CALLER_INPUT, "logic_bug", ev,
                              f"{lg.service} accepted a request from {caller} with missing/unknown input"))
        return out

    def _failed_checks(self, res: JourneyRunResult, owners: dict[str, str], idx: TraceIndex) -> list[Signal]:
        out: list[Signal] = []
        for a in res.failed_assertions:
            svc = owners.get(a.assertion_id) or ("ui" if a.type == "ui" else None)
            if svc is None:
                continue
            ev = [EvidencePointer(kind="assertion", ref=a.assertion_id, quote=_assertion_quote(a))]
            if a.inconclusive:
                out.append(Signal(svc, W_DRIFT, "ui_drift", ev,
                                  f"{a.type} check '{a.assertion_id}' could not locate its target"))
            else:
                out.append(Signal(svc, W_FAILED_CHECK, "logic_bug", ev,
                                  f"{a.type} check '{a.assertion_id}' on {svc} data failed"))
        return out

    def _step_input_refdata(self, res: JourneyRunResult, journey: Journey | None, idx: TraceIndex,
                            diffs: list[RowDiff]) -> list[Signal]:
        """FAIL-004 (a): a step that failed while *its own input* names master data
        that was deleted/changed (a dropdown option for a deleted SKU times out
        without saying which value it wanted)."""
        if journey is None or not diffs:
            return []
        actions = {st.step_id: st.action for st in journey.steps}
        runner_steps = _runner_step_spans(idx)
        out: list[Signal] = []
        for sr in res.steps:
            if sr.status.value not in ("error", "failed") or not sr.error or sr.step_id not in actions:
                continue
            keys = _action_values(actions[sr.step_id])
            for d in diffs:
                hit = next((k for k in sorted(keys) if d.mentions(k)), None)
                if hit is None:
                    continue
                ev = [EvidencePointer(kind="db_diff", ref=d.ref, quote=d.quote)]
                if sr.step_id in runner_steps:
                    sp = runner_steps[sr.step_id]
                    ev.append(_span_ev(sp, _span_quote(sp)))
                out.append(Signal(d.service, W_REFDATA, "data_fault", ev,
                                  f"step '{sr.step_id}' failed on input {hit!r}, which {d.service}.{d.table} "
                                  f"no longer holds as at baseline"))
        return out

    def _refdata_behind_checks(self, res: JourneyRunResult, owners: dict[str, str],
                               diffs: list[RowDiff]) -> list[Signal]:
        """FAIL-004 (b): a data fault that surfaces as a failed check, with no error
        at all (a global stock-ledger invariant over a catalogue that lost a row).
        Only row-level diffs (deleted/inserted reference rows) count: normal O2C
        flows never add or remove master rows, while they do change cells (stock)."""
        rowlevel = [d for d in diffs if d.kind in ("deleted", "inserted")]
        if not rowlevel:
            return []
        out: list[Signal] = []
        seen: set[str] = set()
        for a in res.failed_assertions:
            svc = owners.get(a.assertion_id)
            if a.inconclusive or not svc or svc in seen:
                continue
            mine = [d for d in rowlevel if d.service == svc]
            if not mine:
                continue
            seen.add(svc)
            ev = [EvidencePointer(kind="db_diff", ref=d.ref, quote=d.quote) for d in mine[:2]]
            ev.append(EvidencePointer(kind="assertion", ref=a.assertion_id, quote=_assertion_quote(a)))
            out.append(Signal(svc, W_REFDATA, "data_fault", ev,
                              f"check '{a.assertion_id}' failed on {svc} data whose reference rows changed "
                              f"({', '.join(d.quote for d in mine[:2])})"))
        return out

    def _grounding_failures(self, res: JourneyRunResult, idx: TraceIndex) -> list[Signal]:
        out: list[Signal] = []
        runner_steps = _runner_step_spans(idx)
        for step in res.steps:
            for g in step.grounding:
                if g.tier is not None:
                    continue
                ev = [EvidencePointer(kind="ui_diff", ref=f"grounding:{step.step_id}:{g.selector}",
                                      quote=f"unresolved '{g.intent}' ({g.selector}): {g.tier2_detail or g.method}")]
                sp = runner_steps.get(step.step_id)
                if sp is not None:
                    ev.append(_span_ev(sp, _span_quote(sp)))
                out.append(Signal("ui", W_DRIFT, "ui_drift", ev, f"UI element '{g.intent}' no longer resolves"))
        return out

    # ------------------------------------------------------------------ verdict
    @staticmethod
    def _assertion_owners(journey: Journey | None) -> dict[str, str]:
        if journey is None:
            return {}
        out = {}
        for a in [a for s in journey.steps for a in s.assertions] + list(journey.final_assertions):
            if a.type in ("db", "api"):
                out[a.id] = a.service
            elif a.type == "ui":
                out[a.id] = "ui"
            elif a.type == "invariant" and a.name in INVARIANT_OWNER:
                out[a.id] = INVARIANT_OWNER[a.name]
        return out

    def _verdict(self, res: JourneyRunResult, signals: list[Signal]) -> RCAVerdict:
        signals = [s for s in signals if s.service in SERVICES]
        if not signals:
            return RCAVerdict(run_id=res.run_id, journey_id=res.journey_id, suspected_service="unknown",
                              ranked_services=[], fault_category="unknown", confidence=0.0,
                              summary="No span, log, assertion or grounding evidence implicates a service.",
                              evidence=[], produced_by=self.name)
        # category: strongest kind of evidence present
        cats = {s.category for s in signals}
        if "infra_error" in cats:
            category: FaultCategory = "infra_error"
        elif "data_fault" in cats:
            category = "data_fault"
        elif "logic_bug" in cats:
            category = "logic_bug"
        else:
            category = "ui_drift"
        score: dict[str, float] = defaultdict(float)
        for s in signals:
            score[s.service] += s.weight
        ranked = sorted(score, key=lambda k: (-score[k], SERVICES.index(k)))
        top = ranked[0]
        total = sum(score.values())
        conf = round(score[top] / total, 3) if total else 0.0
        top_sigs = sorted((s for s in signals if s.service == top), key=lambda s: -s.weight)
        evidence: list[EvidencePointer] = []
        seen = set()
        for s in top_sigs + [s for s in signals if s.service != top]:
            for e in s.evidence:
                if (e.kind, e.ref) not in seen and len(evidence) < 8:
                    seen.add((e.kind, e.ref))
                    evidence.append(e)
        why = "; ".join(dict.fromkeys(s.why for s in top_sigs))
        return RCAVerdict(run_id=res.run_id, journey_id=res.journey_id, suspected_service=top,
                          ranked_services=ranked, fault_category=category, confidence=conf,
                          summary=f"{category} in {top}: {why}.", evidence=evidence, produced_by=self.name)


def _runner_step_spans(idx: TraceIndex) -> dict:
    return {s.attributes.get("qa.step_id") or s.step_id: s for s in idx.spans
            if service_of(s) == RUNNER and s.name.startswith("qa.step")}


def _action_values(action) -> set[str]:
    """String inputs a step supplies: a UI value, or strings in an API request body."""
    out: set[str] = set()
    if getattr(action, "value", None) is not None:
        out.add(str(action.value))

    def walk(x):
        if isinstance(x, str):
            out.add(x)
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(getattr(action, "json_body", None))
    return {v for v in out if v and "{" not in v}


def _assertion_quote(a: AssertionResult) -> str:
    q = f"{a.assertion_id} [{a.type}] passed={a.passed}"
    if a.inconclusive:
        q += " inconclusive"
    if a.message:
        q += f": {a.message}"
    return q[:2000]
