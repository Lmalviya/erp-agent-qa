"""Minimal local OTLP/HTTP trace collector + query API.

Accepts the standard OTLP/HTTP protobuf payload on ``POST /v1/traces`` (what
``OTLPSpanExporter`` sends) and indexes spans in SQLite so QA tooling can ask
"give me every span for run X" without a Jaeger/Tempo deployment. It is a
drop-in stand-in: any real OTel Collector could listen on the same port.
"""
from __future__ import annotations

import json
import sqlite3
import threading

from fastapi import FastAPI, Request, Response
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)

from mock_erp.common.settings import Settings
from mock_erp.common.telemetry import fastapi_app_kwargs

settings = Settings.from_env()
settings.ensure_dirs()
_DB_PATH = settings.trace_db_path
_LOCK = threading.Lock()

_KIND = {0: "UNSPECIFIED", 1: "INTERNAL", 2: "SERVER", 3: "CLIENT", 4: "PRODUCER", 5: "CONSUMER"}
_STATUS = {0: "UNSET", 1: "OK", 2: "ERROR"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS spans (
    trace_id TEXT NOT NULL,
    span_id TEXT NOT NULL,
    parent_span_id TEXT,
    name TEXT NOT NULL,
    service TEXT NOT NULL,
    kind TEXT NOT NULL,
    start_ns INTEGER NOT NULL,
    end_ns INTEGER NOT NULL,
    status_code TEXT NOT NULL,
    status_message TEXT,
    attributes TEXT NOT NULL,
    events TEXT NOT NULL,
    run_id TEXT,
    journey_id TEXT,
    step_id TEXT,
    PRIMARY KEY (trace_id, span_id)
);
CREATE INDEX IF NOT EXISTS idx_spans_run ON spans(run_id);
CREATE INDEX IF NOT EXISTS idx_spans_trace ON spans(trace_id);
"""


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_DB_PATH, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


with _conn() as _c:
    _c.execute("PRAGMA journal_mode=WAL")
    _c.executescript(_SCHEMA)


def _any_value(v):
    which = v.WhichOneof("value")
    if which is None:
        return None
    if which == "array_value":
        return [_any_value(x) for x in v.array_value.values]
    if which == "kvlist_value":
        return {kv.key: _any_value(kv.value) for kv in v.kvlist_value.values}
    if which == "bytes_value":
        return v.bytes_value.hex()
    return getattr(v, which)


def _attrs(kvs) -> dict:
    return {kv.key: _any_value(kv.value) for kv in kvs}


app = FastAPI(title="Mock ERP - Local OTLP Collector", **fastapi_app_kwargs())


@app.get("/health")
def health():
    return {"service": "collector", "status": "ok"}


@app.post("/v1/traces")
async def ingest(request: Request):
    req = ExportTraceServiceRequest()
    req.ParseFromString(await request.body())
    rows = []
    for rs in req.resource_spans:
        service = _attrs(rs.resource.attributes).get("service.name", "unknown")
        for ss in rs.scope_spans:
            for sp in ss.spans:
                attrs = _attrs(sp.attributes)
                events = [
                    {"name": e.name, "time_ns": e.time_unix_nano, "attributes": _attrs(e.attributes)}
                    for e in sp.events
                ]
                rows.append((
                    sp.trace_id.hex(), sp.span_id.hex(), sp.parent_span_id.hex() or None,
                    sp.name, service, _KIND.get(sp.kind, str(sp.kind)),
                    sp.start_time_unix_nano, sp.end_time_unix_nano,
                    _STATUS.get(sp.status.code, str(sp.status.code)), sp.status.message or None,
                    json.dumps(attrs, default=str), json.dumps(events, default=str),
                    attrs.get("qa.run_id"), attrs.get("qa.journey_id"), attrs.get("qa.step_id"),
                ))
    with _LOCK:
        conn = _conn()
        try:
            conn.executemany("INSERT OR REPLACE INTO spans VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        finally:
            conn.close()
    return Response(ExportTraceServiceResponse().SerializeToString(), media_type="application/x-protobuf")


def _rows(sql: str, params: tuple) -> list[dict]:
    conn = _conn()
    try:
        out = []
        for r in conn.execute(sql, params).fetchall():
            d = dict(r)
            d["attributes"] = json.loads(d["attributes"])
            d["events"] = json.loads(d["events"])
            out.append(d)
        return out
    finally:
        conn.close()


@app.get("/api/spans")
def query_spans(run_id: str | None = None, trace_id: str | None = None, service: str | None = None,
                status_code: str | None = None, limit: int = 5000):
    clauses, params = [], []
    for col, val in (("run_id", run_id), ("trace_id", trace_id), ("service", service), ("status_code", status_code)):
        if val is not None:
            clauses.append(f"{col} = ?")
            params.append(val)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return _rows(f"SELECT * FROM spans {where} ORDER BY start_ns LIMIT ?", (*params, limit))


@app.get("/api/traces/{trace_id}")
def get_trace(trace_id: str):
    return _rows("SELECT * FROM spans WHERE trace_id = ? ORDER BY start_ns", (trace_id,))
