"""Thin read client for the local trace collector (grows into otel_client in M4)."""
from __future__ import annotations

import httpx

from erp_qa.core.schemas import TelemetrySpan


class CollectorClient:
    def __init__(self, base_url: str, timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def spans_for_run(self, run_id: str) -> list[TelemetrySpan]:
        r = httpx.get(f"{self.base_url}/api/spans", params={"run_id": run_id}, timeout=self.timeout)
        r.raise_for_status()
        return [TelemetrySpan.model_validate(s) for s in r.json()]

    def trace(self, trace_id: str) -> list[TelemetrySpan]:
        r = httpx.get(f"{self.base_url}/api/traces/{trace_id}", timeout=self.timeout)
        r.raise_for_status()
        return [TelemetrySpan.model_validate(s) for s in r.json()]
