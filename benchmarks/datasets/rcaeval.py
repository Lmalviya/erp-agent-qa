"""RCAEval adapter (Pham et al., "RCAEval: A Benchmark for Root Cause Analysis
of Microservice Systems", Zenodo record 14590730).

Layout inside each ``RE{1,2,3}-{OB,SS,TT}.zip``::

    RE3-OB/<service>_<fault>/<instance>/inject_time.txt   unix seconds
                                        metrics.csv | data.csv (RE1)
                                        logs.csv     (RE2/RE3)
                                        traces.csv   (RE2/RE3; may be header-only)
                                        root_cause.txt (some RE3 cases)

The ground-truth root-cause service and fault come from the case directory
name. Cases are read straight from the zip (no extraction of ~GBs needed).
Traces are normalised to the same fields as ``erp_qa.core.schemas.TelemetrySpan``
so the M4 RCA agent consumes mock-ERP and RCAEval traces through one interface.
"""
from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from pydantic import BaseModel, Field

ZENODO_RECORD = "14590730"


class RCACase(BaseModel):
    dataset: str = Field(description="e.g. RE3-OB")
    case: str = Field(description="directory name, e.g. checkoutservice_f1")
    root_cause_service: str
    fault: str
    instance: str
    inject_time: int
    files: list[str]

    @property
    def has_traces(self) -> bool:
        return "traces.csv" in self.files

    @property
    def has_logs(self) -> bool:
        return "logs.csv" in self.files


class RCASpan(BaseModel):
    trace_id: str
    span_id: str
    parent_span_id: str | None
    service: str
    operation: str
    start_us: int
    duration_us: int
    status_code: str | None


class RCALog(BaseModel):
    timestamp_ns: int
    service: str
    message: str


def _split_case(name: str) -> tuple[str, str]:
    service, _, fault = name.rpartition("_")
    if not service:
        raise ValueError(f"cannot parse case name {name!r}")
    return service, fault


@dataclass
class RCAEvalArchive:
    path: Path

    def __post_init__(self):
        self.path = Path(self.path)
        self._zip = zipfile.ZipFile(self.path)
        self.dataset = self.path.stem

    def cases(self) -> list[RCACase]:
        groups: dict[tuple[str, str], list[str]] = {}
        for n in self._zip.namelist():
            parts = n.split("/")
            if len(parts) == 4 and parts[3]:
                groups.setdefault((parts[1], parts[2]), []).append(parts[3])
        out = []
        for (case, inst), files in sorted(groups.items()):
            svc, fault = _split_case(case)
            raw = self._zip.read(f"{self.dataset}/{case}/{inst}/inject_time.txt").decode().strip()
            out.append(RCACase(dataset=self.dataset, case=case, root_cause_service=svc, fault=fault,
                               instance=inst, inject_time=int(float(raw)), files=sorted(files)))
        return out

    def _csv(self, c: RCACase, name: str) -> Iterator[dict]:
        with self._zip.open(f"{c.dataset}/{c.case}/{c.instance}/{name}") as fh:
            yield from csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8", errors="replace"))

    def traces(self, c: RCACase, limit: int | None = None) -> Iterator[RCASpan]:
        for i, r in enumerate(self._csv(c, "traces.csv")):
            if limit is not None and i >= limit:
                return
            parent = (r.get("parentSpanID") or "").strip() or None
            yield RCASpan(trace_id=r["traceID"], span_id=r["spanID"], parent_span_id=parent,
                          service=r["serviceName"], operation=r.get("operationName") or r.get("methodName") or "",
                          start_us=int(float(r["startTime"])), duration_us=int(float(r["duration"])),
                          status_code=(r.get("statusCode") or None))

    def logs(self, c: RCACase, limit: int | None = None) -> Iterator[RCALog]:
        for i, r in enumerate(self._csv(c, "logs.csv")):
            if limit is not None and i >= limit:
                return
            yield RCALog(timestamp_ns=int(float(r["timestamp"])), service=r["container_name"], message=r["message"])

    def metric_columns(self, c: RCACase) -> list[str]:
        name = "data.csv" if "data.csv" in c.files else "metrics.csv"
        return next(csv.reader(io.TextIOWrapper(
            self._zip.open(f"{c.dataset}/{c.case}/{c.instance}/{name}"), encoding="utf-8")))
