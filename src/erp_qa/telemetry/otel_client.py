"""RCA trace index (M4): spans + structured logs for one QA run, joined by ids.

The RCA agent never sees raw telemetry stores. It reads one :class:`TraceIndex`
per run, built by :class:`OtelClient` from

* the local collector (``/api/spans?run_id=``) -> :class:`TelemetrySpan`
* the services' JSONL logs (``log_path`` in the sandbox manifest), which carry
  ``trace_id``/``span_id``/``qa.run_id`` because the log handler stamps them.

Every log line gets a stable reference ``log:<service>:<line_no>`` (1-based line
in that service's JSONL file), so an evidence pointer can be checked against
the file after the fact. Span ids are checked against the index. Nothing in
this module scores or decides anything; see ``erp_qa.rca``.

Design notes are in docs/engineering_notes/decisions/ADR-003_rca_trace_indexing.md.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from erp_qa.core.sandbox import Sandbox
from erp_qa.core.schemas import SERVICES, TelemetrySpan
from erp_qa.telemetry.collector_client import CollectorClient

RUNNER = "runner"


def service_of(span: TelemetrySpan) -> str:
    """'erp-billing' -> 'billing'; the QA runner's own spans -> 'runner'."""
    s = span.service
    if s.startswith("erp-qa"):
        return RUNNER
    s = s.removeprefix("erp-")
    return s


def http_status(span: TelemetrySpan) -> int | None:
    v = span.attributes.get("http.response.status_code")
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def is_error_span(span: TelemetrySpan) -> bool:
    """ERROR status, an HTTP status >= 400 or a recorded exception."""
    sc = http_status(span)
    return span.status_code == "ERROR" or (sc is not None and sc >= 400) or bool(exception_events(span))


def exception_events(span: TelemetrySpan) -> list[dict[str, Any]]:
    return [e for e in span.events if e.get("name") == "exception"]


@dataclass(frozen=True)
class LogRecord:
    ref: str                    # log:<service>:<line_no>
    service: str
    line_no: int
    level: str
    message: str
    trace_id: str | None
    span_id: str | None
    fields: dict[str, Any]
    raw: str                    # the verbatim JSONL line (quotes are checked against it)


@dataclass
class TraceIndex:
    """Spans and logs of one run with parent/child and span->log joins."""

    run_id: str
    spans: list[TelemetrySpan]
    logs: list[LogRecord] = field(default_factory=list)

    def __post_init__(self):
        self.by_id: dict[str, TelemetrySpan] = {s.span_id: s for s in self.spans}
        self.children: dict[str, list[TelemetrySpan]] = defaultdict(list)
        for s in self.spans:
            if s.parent_span_id:
                self.children[s.parent_span_id].append(s)
        for kids in self.children.values():
            kids.sort(key=lambda x: x.start_ns)
        self.logs_by_span: dict[str, list[LogRecord]] = defaultdict(list)
        for lg in self.logs:
            if lg.span_id:
                self.logs_by_span[lg.span_id].append(lg)
        self.log_by_ref = {lg.ref: lg for lg in self.logs}

    # ---------------------------------------------------------------- structure
    def parent(self, span: TelemetrySpan) -> TelemetrySpan | None:
        return self.by_id.get(span.parent_span_id) if span.parent_span_id else None

    def service_spans(self) -> list[TelemetrySpan]:
        """Spans emitted by the system under test (the runner's own spans excluded)."""
        return [s for s in self.spans if service_of(s) != RUNNER]

    def error_spans(self) -> list[TelemetrySpan]:
        return sorted((s for s in self.service_spans() if is_error_span(s)), key=lambda s: s.start_ns)

    def has_error_descendant(self, span: TelemetrySpan) -> bool:
        stack = list(self.children.get(span.span_id, ()))
        while stack:
            s = stack.pop()
            if is_error_span(s):
                return True
            stack.extend(self.children.get(s.span_id, ()))
        return False

    def origin_error_spans(self) -> list[TelemetrySpan]:
        """Error spans with no erroring descendant: where an error *started*,
        as opposed to callers that only propagated it (502 wrapping a 422)."""
        return [s for s in self.error_spans() if not self.has_error_descendant(s)]

    def caller_service(self, span: TelemetrySpan) -> str | None:
        """Service that issued the request a SERVER span is handling (via its CLIENT parent)."""
        p = self.parent(span)
        while p is not None and service_of(p) == service_of(span):
            p = self.parent(p)
        return service_of(p) if p is not None else None

    def logs_at_or_below(self, level: str = "WARNING") -> list[LogRecord]:
        order = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
        lim = order[level]
        return [lg for lg in self.logs if order.get(lg.level, 0) >= lim]

    def owning_span(self, lg: LogRecord) -> TelemetrySpan | None:
        return self.by_id.get(lg.span_id) if lg.span_id else None


class LogStore:
    """Incremental reader over the services' JSONL logs, indexed by ``qa.run_id``.

    Files only grow during an evaluation, so each call reads just the new tail.
    """

    def __init__(self, paths: dict[str, Path]):
        self.paths = {k: Path(v) for k, v in paths.items()}
        self._offset: dict[str, int] = {k: 0 for k in self.paths}
        self._line_no: dict[str, int] = {k: 0 for k in self.paths}
        self._by_run: dict[str, list[LogRecord]] = defaultdict(list)

    @classmethod
    def from_sandbox(cls, sb: Sandbox) -> LogStore:
        return cls({name: Path(info.log_path) for name, info in sb.services.items() if info.log_path})

    def _refresh(self) -> None:
        for svc, path in self.paths.items():
            if not path.exists():
                continue
            with open(path, "rb") as fh:
                fh.seek(self._offset[svc])
                data = fh.read()
            end = data.rfind(b"\n")
            if end < 0:
                continue
            chunk, self._offset[svc] = data[: end + 1], self._offset[svc] + end + 1
            for raw in chunk.decode("utf-8", errors="replace").splitlines():
                self._line_no[svc] += 1
                try:
                    d = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                run = d.get("qa.run_id")
                if not run:
                    continue
                n = self._line_no[svc]
                self._by_run[run].append(LogRecord(
                    ref=f"log:{svc}:{n}", service=svc, line_no=n, level=str(d.get("level", "")),
                    message=str(d.get("message", "")), trace_id=d.get("trace_id"), span_id=d.get("span_id"),
                    fields=d.get("fields") or {}, raw=raw))

    def for_run(self, run_id: str) -> list[LogRecord]:
        self._refresh()
        return list(self._by_run.get(run_id, ()))

    def read_line(self, ref: str) -> str | None:
        """Re-read a referenced line from disk (used by the evidence validator)."""
        try:
            _, svc, n = ref.split(":")
            path, n = self.paths[svc], int(n)
        except (ValueError, KeyError):
            return None
        if n < 1 or not path.exists():
            return None
        with open(path, encoding="utf-8", errors="replace") as fh:
            for i, line in enumerate(fh, 1):
                if i == n:
                    return line.rstrip("\n")
        return None


class OtelClient:
    """Builds :class:`TraceIndex` objects for finished runs."""

    def __init__(self, sb: Sandbox, *, collector: CollectorClient | None = None, logs: LogStore | None = None):
        self.sb = sb
        self.collector = collector or CollectorClient(sb.collector_url)
        self.logs = logs or LogStore.from_sandbox(sb)

    def index(self, run_id: str, *, settle_s: float = 3.0, poll_s: float = 0.1) -> TraceIndex:
        """Fetch spans and logs for ``run_id``. Span export is batched, so we
        poll until the span count is unchanged between two reads (or
        ``settle_s`` elapses) before building the index."""
        import time
        deadline = time.monotonic() + settle_s
        spans = self.collector.spans_for_run(run_id)
        while time.monotonic() < deadline:
            time.sleep(poll_s)
            again = self.collector.spans_for_run(run_id)
            if len(again) == len(spans):
                spans = again
                break
            spans = again
        return TraceIndex(run_id=run_id, spans=spans, logs=self.logs.for_run(run_id))


def known_services() -> tuple[str, ...]:
    return SERVICES
