"""Tracing for the QA runner itself (service.name = erp-qa-runner).

The runner opens a root span per journey run and a child span per step; the
step span's context (W3C traceparent) and the QA correlation baggage are
injected into every browser/API request of that step, so the whole run —
runner -> UI -> CRM -> Inventory/Billing/Fulfillment — is ONE trace.
"""
from __future__ import annotations

from opentelemetry import baggage, trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.propagate import inject
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

_PROVIDERS: dict[str, TracerProvider] = {}


def runner_tracer(collector_url: str) -> tuple[trace.Tracer, TracerProvider]:
    """One provider per collector URL (not the global one, so tests can coexist)."""
    if collector_url not in _PROVIDERS:
        provider = TracerProvider(resource=Resource.create({"service.name": "erp-qa-runner"}))
        provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(endpoint=f"{collector_url}/v1/traces", timeout=5)))
        _PROVIDERS[collector_url] = provider
    provider = _PROVIDERS[collector_url]
    return provider.get_tracer("erp_qa.runner"), provider


def propagation_headers(span: trace.Span, journey_id: str, run_id: str, step_id: str | None) -> dict[str, str]:
    ctx: Context = trace.set_span_in_context(span)
    ctx = baggage.set_baggage("qa.journey_id", journey_id, context=ctx)
    ctx = baggage.set_baggage("qa.run_id", run_id, context=ctx)
    if step_id:
        ctx = baggage.set_baggage("qa.step_id", step_id, context=ctx)
    headers: dict[str, str] = {}
    inject(headers, context=ctx)
    return headers


def ids(span: trace.Span) -> tuple[str, str]:
    sc = span.get_span_context()
    return format(sc.trace_id, "032x"), format(sc.span_id, "016x")
