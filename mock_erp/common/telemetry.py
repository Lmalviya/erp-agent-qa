"""OpenTelemetry wiring shared by every mock ERP service.

Design (see ADR-001 / M1 report):
* Each service process owns one TracerProvider exporting OTLP/HTTP protobuf to
  the local collector (``mock_erp.collector``). Swapping in a real OTel
  Collector / Jaeger only requires pointing ERP_COLLECTOR_PORT elsewhere.
* W3C ``traceparent`` + ``baggage`` are propagated manually (no auto-
  instrumentation packages) so the propagation path is explicit and auditable.
* QA correlation ids (``qa.journey_id``, ``qa.run_id``, ``qa.step_id``) travel
  as W3C baggage and are stamped onto *every* span by ``QABaggageSpanProcessor``.
* ``SimpleSpanProcessor`` is used deliberately: spans are exported before the
  HTTP response returns, so a test can query the trace immediately after a
  step with no flush race. Cost: a few ms per request (documented trade-off).
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx
from opentelemetry import baggage, context, trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.propagate import extract, inject
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.trace import SpanKind, Status, StatusCode

QA_BAGGAGE_KEYS = ("qa.journey_id", "qa.run_id", "qa.step_id")


class QABaggageSpanProcessor(SpanProcessor):
    """Copy QA correlation baggage onto every span at start time."""

    def on_start(self, span, parent_context=None):  # noqa: D401
        ctx = parent_context if parent_context is not None else context.get_current()
        for key in QA_BAGGAGE_KEYS:
            value = baggage.get_baggage(key, ctx)
            if value is not None:
                span.set_attribute(key, str(value))

    def on_end(self, span):
        pass

    def shutdown(self):
        pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


def init_tracing(service_name: str, collector_url: str) -> TracerProvider:
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    provider.add_span_processor(QABaggageSpanProcessor())
    provider.add_span_processor(
        SimpleSpanProcessor(OTLPSpanExporter(endpoint=f"{collector_url}/v1/traces", timeout=5))
    )
    trace.set_tracer_provider(provider)
    return provider


# --------------------------------------------------------------------------- logging
class JsonTraceLogHandler(logging.Handler):
    """Structured JSONL log handler that stamps trace/span/QA ids on each record."""

    def __init__(self, path: Path, service: str):
        super().__init__()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        self._service = service

    def emit(self, record: logging.LogRecord) -> None:
        span = trace.get_current_span()
        sc = span.get_span_context()
        entry: dict[str, Any] = {
            "ts": round(time.time(), 6),
            "service": self._service,
            "level": record.levelname,
            "message": record.getMessage(),
            "trace_id": format(sc.trace_id, "032x") if sc.is_valid else None,
            "span_id": format(sc.span_id, "016x") if sc.is_valid else None,
        }
        for key in QA_BAGGAGE_KEYS:
            val = baggage.get_baggage(key)
            if val is not None:
                entry[key] = str(val)
        extra = getattr(record, "fields", None)
        if extra:
            entry["fields"] = extra
        line = json.dumps(entry, default=str)
        with open(self._path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def get_logger(service: str, log_path: Path) -> logging.Logger:
    logger = logging.getLogger(f"mock_erp.{service}")
    if not any(isinstance(h, JsonTraceLogHandler) for h in logger.handlers):
        logger.addHandler(JsonTraceLogHandler(log_path, service))
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger


# --------------------------------------------------------------------------- server side
def fastapi_app_kwargs() -> dict:
    """Disable FastAPI's *native* OpenTelemetry (FastAPI >= 0.16x ships one).

    Without this every request produces TWO sibling SERVER spans: FastAPI's
    own and ours (see FAIL-001). We keep our explicit middleware as the single
    source of server spans so behaviour is identical across FastAPI versions.
    """
    import inspect

    from fastapi import FastAPI

    if "telemetry" in inspect.signature(FastAPI.__init__).parameters:
        return {"telemetry": {"tracing": False, "metrics": False, "logs": False, "operation_spans": False}}
    return {}


def install_server_middleware(app, service_name: str) -> None:
    """Create a SERVER span per request, continuing the caller's trace."""
    tracer = trace.get_tracer(f"mock_erp.{service_name}")

    @app.middleware("http")
    async def _otel_server_span(request, call_next):
        # Harness/ops endpoints are not business traffic: keep them out of traces.
        if request.url.path in ("/health", "/favicon.ico") or request.url.path.startswith("/admin/"):
            return await call_next(request)
        parent_ctx = extract(dict(request.headers))
        token = context.attach(parent_ctx)
        try:
            with tracer.start_as_current_span(
                f"{request.method} {request.url.path}",
                kind=SpanKind.SERVER,
                attributes={
                    "http.request.method": request.method,
                    "url.path": request.url.path,
                    "erp.service": service_name,
                },
                record_exception=True,
                set_status_on_exception=True,
            ) as span:
                response = await call_next(request)
                route = request.scope.get("route")
                if route is not None and getattr(route, "path", None):
                    span.update_name(f"{request.method} {route.path}")
                    span.set_attribute("http.route", route.path)
                span.set_attribute("http.response.status_code", response.status_code)
                if response.status_code >= 500:
                    span.set_status(Status(StatusCode.ERROR, f"HTTP {response.status_code}"))
                return response
        finally:
            context.detach(token)


# --------------------------------------------------------------------------- client side
def traced_request(
    peer_service: str,
    method: str,
    url: str,
    *,
    json_body: Any = None,
    params: dict | None = None,
    timeout: float = 10.0,
) -> httpx.Response:
    """Outbound HTTP call wrapped in a CLIENT span with context injection."""
    tracer = trace.get_tracer("mock_erp.http_client")
    path = httpx.URL(url).path
    with tracer.start_as_current_span(
        f"{method} {peer_service}{path}",
        kind=SpanKind.CLIENT,
        attributes={"peer.service": peer_service, "http.request.method": method, "url.full": url},
    ) as span:
        headers: dict[str, str] = {}
        inject(headers)
        try:
            resp = httpx.request(method, url, json=json_body, params=params, headers=headers, timeout=timeout)
        except httpx.HTTPError as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, f"transport error: {type(exc).__name__}"))
            raise
        span.set_attribute("http.response.status_code", resp.status_code)
        if resp.status_code >= 500:
            span.set_status(Status(StatusCode.ERROR, f"HTTP {resp.status_code}"))
        return resp
