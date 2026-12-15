"""Sandbox discovery: the QA agent talks to the system under test only via the
manifest written by ``python -m mock_erp up`` (URLs, DB paths, collector).
This keeps erp_qa independent of mock_erp internals (it never imports it)."""
from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import BaseModel

DEFAULT_MANIFEST = Path(__file__).resolve().parents[3] / "var" / "sandbox.json"


class ServiceInfo(BaseModel):
    url: str
    db_path: str | None = None
    baseline_snapshot: str | None = None
    log_path: str | None = None


class Sandbox(BaseModel):
    schema_version: int
    ui_url: str
    collector_url: str
    services: dict[str, ServiceInfo]

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Sandbox":
        p = Path(path or os.environ.get("ERP_QA_MANIFEST") or DEFAULT_MANIFEST)
        if not p.exists():
            raise FileNotFoundError(f"sandbox manifest not found at {p}; start it with `python -m mock_erp up`")
        return cls.model_validate(json.loads(p.read_text()))

    def url(self, service: str) -> str:
        return self.services[service].url
