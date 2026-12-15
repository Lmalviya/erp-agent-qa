"""Runtime settings for the mock O2C ERP sandbox.

All values come from environment variables so that tests can boot an isolated
stack (different ports, temp var dir) without touching a developer's stack.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# Logical service name -> port offset from ERP_BASE_PORT.
SERVICE_PORT_OFFSETS: dict[str, int] = {
    "ui": 0,
    "crm": 1,
    "inventory": 2,
    "billing": 3,
    "fulfillment": 4,
}
# Services that own a SQLite database (the UI is stateless).
DB_SERVICES = ("crm", "inventory", "billing", "fulfillment")


@dataclass(frozen=True)
class Settings:
    var_dir: Path
    base_port: int
    collector_port: int
    host: str = "127.0.0.1"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            var_dir=Path(os.environ.get("ERP_VAR_DIR", REPO_ROOT / "var")).resolve(),
            base_port=int(os.environ.get("ERP_BASE_PORT", "8100")),
            collector_port=int(os.environ.get("ERP_COLLECTOR_PORT", "4318")),
            host=os.environ.get("ERP_HOST", "127.0.0.1"),
        )

    def port(self, service: str) -> int:
        return self.base_port + SERVICE_PORT_OFFSETS[service]

    def url(self, service: str) -> str:
        return f"http://{self.host}:{self.port(service)}"

    @property
    def collector_url(self) -> str:
        return f"http://{self.host}:{self.collector_port}"

    def db_path(self, service: str) -> Path:
        return self.var_dir / "db" / f"{service}.sqlite3"

    def snapshot_path(self, service: str) -> Path:
        return self.var_dir / "snapshots" / f"{service}.baseline.sqlite3"

    def log_path(self, service: str) -> Path:
        return self.var_dir / "logs" / f"{service}.jsonl"

    @property
    def trace_db_path(self) -> Path:
        return self.var_dir / "telemetry" / "traces.sqlite3"

    @property
    def manifest_path(self) -> Path:
        return self.var_dir / "sandbox.json"

    def ensure_dirs(self) -> None:
        for sub in ("db", "snapshots", "logs", "telemetry", "reports"):
            (self.var_dir / sub).mkdir(parents=True, exist_ok=True)
