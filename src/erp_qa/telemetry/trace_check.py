"""Deterministic verification that a run produced one connected, correlated trace."""
from __future__ import annotations

from pydantic import BaseModel, Field

from erp_qa.core.schemas import TelemetrySpan
from erp_qa.telemetry.collector_client import CollectorClient

RUNNER = "qa-runner"
# Orchestrated saga topology: CRM fans out to the three downstream services.
EXPECTED_EDGES = (
    (RUNNER, "ui"),
    ("ui", "crm"),
    ("crm", "inventory"),
    ("crm", "billing"),
    ("crm", "fulfillment"),
)
EXPECTED_SERVICES = (RUNNER, "ui", "crm", "inventory", "billing", "fulfillment")


def short_service(name: str) -> str:
    return name.removeprefix("erp-")


class TraceCheckResult(BaseModel):
    run_id: str
    trace_ids: list[str]
    span_count: int
    services: list[str]
    missing_services: list[str]
    orphan_span_ids: list[str] = Field(description="parent_span_id points at a span not in the trace")
    root_span_ids: list[str]
    spans_missing_correlation: list[str] = Field(description="spans without qa.run_id/qa.step_id")
    edges: list[str]
    missing_edges: list[str]
    error_span_ids: list[str]
    duplicate_server_span_ids: list[str] = Field(
        description="SERVER spans sharing a parent+name with another SERVER span (double instrumentation)")
    client_spans_without_single_server_child: list[str] = Field(
        description="inter-service CLIENT spans that do not have exactly one SERVER child")
    passed: bool


def check_spans(run_id: str, run_spans: list[TelemetrySpan], trace_spans: list[TelemetrySpan]) -> TraceCheckResult:
    trace_ids = sorted({s.trace_id for s in run_spans})
    by_id = {s.span_id: s for s in trace_spans}
    services = sorted({short_service(s.service) for s in trace_spans})
    roots = [s.span_id for s in trace_spans if s.parent_span_id is None]
    orphans = [s.span_id for s in trace_spans if s.parent_span_id and s.parent_span_id not in by_id]
    uncorrelated = [
        s.span_id for s in trace_spans
        if s.parent_span_id is not None and (s.run_id != run_id or s.step_id is None)
    ]
    edges = set()
    for s in trace_spans:
        parent = by_id.get(s.parent_span_id or "")
        if parent and short_service(parent.service) != short_service(s.service):
            edges.add((short_service(parent.service), short_service(s.service)))
    missing_edges = [f"{a}->{b}" for a, b in EXPECTED_EDGES if (a, b) not in edges]
    missing_services = [s for s in EXPECTED_SERVICES if s not in services]
    errors = [s.span_id for s in trace_spans if s.status_code == "ERROR"]
    seen: dict[tuple, str] = {}
    duplicates: list[str] = []
    server_children: dict[str, int] = {}
    for s in trace_spans:
        if s.kind != "SERVER":
            continue
        key = (s.parent_span_id, s.name, short_service(s.service))
        if key in seen:
            duplicates.append(s.span_id)
        seen[key] = s.span_id
        if s.parent_span_id:
            server_children[s.parent_span_id] = server_children.get(s.parent_span_id, 0) + 1
    bad_clients = [s.span_id for s in trace_spans
                   if s.kind == "CLIENT" and server_children.get(s.span_id, 0) != 1]
    passed = (len(trace_ids) == 1 and len(roots) == 1 and not orphans and not uncorrelated
              and not missing_edges and not missing_services and not duplicates and not bad_clients
              and len(trace_spans) == len(run_spans))
    return TraceCheckResult(
        run_id=run_id, trace_ids=trace_ids, span_count=len(trace_spans), services=services,
        missing_services=missing_services, orphan_span_ids=orphans, root_span_ids=roots,
        spans_missing_correlation=uncorrelated, edges=sorted(f"{a}->{b}" for a, b in edges),
        missing_edges=missing_edges, error_span_ids=errors, duplicate_server_span_ids=duplicates,
        client_spans_without_single_server_child=bad_clients, passed=passed,
    )


def check_run_trace(collector: CollectorClient, run_id: str) -> TraceCheckResult:
    run_spans = collector.spans_for_run(run_id)
    trace_ids = sorted({s.trace_id for s in run_spans})
    trace_spans = [sp for t in trace_ids for sp in collector.trace(t)]
    return check_spans(run_id, run_spans, trace_spans)


def render_tree(spans: list[TelemetrySpan]) -> str:
    """ASCII parent/child tree for docs and debugging."""
    children: dict[str | None, list[TelemetrySpan]] = {}
    for s in sorted(spans, key=lambda s: s.start_ns):
        children.setdefault(s.parent_span_id, []).append(s)
    lines: list[str] = []

    def walk(span: TelemetrySpan, depth: int) -> None:
        flag = " !ERROR" if span.status_code == "ERROR" else ""
        lines.append(f"{'  ' * depth}[{short_service(span.service)}] {span.name} ({span.duration_ms:.1f} ms){flag}")
        for c in children.get(span.span_id, []):
            walk(c, depth + 1)

    for root in children.get(None, []):
        walk(root, 0)
    return "\n".join(lines)
