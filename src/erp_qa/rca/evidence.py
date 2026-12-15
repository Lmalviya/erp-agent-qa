"""Evidence validation: does every pointer in a verdict resolve to something real?

A pointer is *hallucinated* when its ref does not exist in the run's telemetry
or result, or when its quote is not actually present in what it points at.
Used for every verdict the RCA agent and every baseline (LLM ones included)
produce, so the "no hallucinated span ids" criterion is measured, not assumed.
"""
from __future__ import annotations

from erp_qa.core.schemas import RCAVerdict
from erp_qa.rca.rca_agent import RCAContext


def _norm(s: str) -> str:
    return " ".join(str(s).split())


def invalid_evidence(verdict: RCAVerdict, ctx: RCAContext) -> list[str]:
    """Return '<kind>:<ref> (<reason>)' for every pointer that does not resolve."""
    bad: list[str] = []
    idx = ctx.index
    grounding = ctx.grounding_refs()
    diffs = {d.ref: d for d in ctx.diffs}
    aids = ctx.assertion_ids
    for ev in verdict.evidence:
        tag = f"{ev.kind}:{ev.ref}"
        if ev.kind == "span":
            sp = idx.by_id.get(ev.ref)
            if sp is None:
                bad.append(f"{tag} (no such span in run)")
            elif ev.trace_id and ev.trace_id != sp.trace_id:
                bad.append(f"{tag} (trace_id mismatch)")
        elif ev.kind == "log":
            lg = idx.log_by_ref.get(ev.ref)
            if lg is None:
                bad.append(f"{tag} (no such log line in run)")
            elif _norm(ev.quote) not in _norm(lg.raw) and _norm(ev.quote) not in _norm(lg.message):
                bad.append(f"{tag} (quote not in line)")
        elif ev.kind == "assertion":
            if ev.ref not in aids:
                bad.append(f"{tag} (no such assertion)")
        elif ev.kind == "db_diff":
            if ev.ref not in diffs:
                bad.append(f"{tag} (no such master-data diff)")
        elif ev.kind == "ui_diff":
            if ev.ref not in grounding:
                bad.append(f"{tag} (no such grounding record)")
        else:
            bad.append(f"{tag} (kind not resolvable for mock-ERP runs)")
    # the schema-level check (span ids / assertion ids) must agree
    for ref in verdict.validate_evidence(idx.spans, aids):
        if not any(b.startswith((f"span:{ref}", f"assertion:{ref}")) for b in bad):
            bad.append(f"{ref} (schema validator)")
    return bad
