"""Journey coverage map: what each journey exercises, from three sources.

1. *Runtime*: SERVER spans of a clean run -> ``"svc METHOD /route"`` set.
2. *Definition*: selectors, API fields, DB columns, literal values in the YAML.
3. *Data*: literal values that are primary keys of rows in the clean baseline
   snapshots, plus one hop of enrichment (a row's string values, and rows
   those values key) - e.g. customer C004 -> region DE -> tax rate row DE/VAT.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from erp_qa.core.sandbox import Sandbox
from erp_qa.core.schemas import APIAction, APIAssertion, DBAssertion, Journey, TelemetrySpan, UIAction, UIAssertion


@dataclass
class JourneyCoverage:
    journey_id: str
    routes: set[str] = field(default_factory=set)
    services: set[str] = field(default_factory=set)
    selector_ids: set[str] = field(default_factory=set)
    api_fields: set[str] = field(default_factory=set)
    db_columns: set[str] = field(default_factory=set)
    row_keys: set[str] = field(default_factory=set)
    values: set[str] = field(default_factory=set)
    text: str = ""


def _strings(obj: Any) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in _strings(v)]
    if isinstance(obj, (list, tuple)):
        return [s for v in obj for s in _strings(v)]
    return []


class RowIndex:
    """PK value -> (service, table, row string values), from clean baseline snapshots."""

    def __init__(self, sandbox: Sandbox):
        self.rows: dict[str, list[tuple[str, str, list[str]]]] = {}
        for svc, info in sandbox.services.items():
            db = info.baseline_snapshot or info.db_path
            if not db or not Path(db).exists():
                continue
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            try:
                for (table,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                    cols = con.execute(f"PRAGMA table_info({table})").fetchall()
                    pk = [c[1] for c in cols if c[5]]
                    if len(pk) != 1:
                        continue
                    names = [c[1] for c in cols]
                    for row in con.execute(f"SELECT * FROM {table}"):
                        rec = dict(zip(names, row))
                        key = rec[pk[0]]
                        if isinstance(key, str):
                            vals = [v for v in rec.values() if isinstance(v, str)]
                            self.rows.setdefault(key, []).append((svc, table, vals))
            finally:
                con.close()

    def expand(self, literals: set[str]) -> tuple[set[str], set[str]]:
        keys, values = set(), set()
        frontier = {s for s in literals if s in self.rows}
        for _hop in range(2):  # the literal's row, then rows keyed by its values
            nxt = set()
            for k in frontier - keys:
                keys.add(k)
                for _svc, _table, vals in self.rows[k]:
                    values |= set(vals)
                    nxt |= {v for v in vals if v in self.rows}
            frontier = nxt
        return keys, values


def build_coverage(journey: Journey, server_spans: list[TelemetrySpan], rows: RowIndex,
                   yaml_text: str = "") -> JourneyCoverage:
    cov = JourneyCoverage(journey_id=journey.journey_id, text=yaml_text)
    for s in server_spans:
        if s.kind.upper().endswith("SERVER"):
            svc = s.attributes.get("erp.service") or s.service.removeprefix("erp-")
            m, r = s.attributes.get("http.request.method"), s.attributes.get("http.route")
            if m and r:
                cov.routes.add(f"{svc} {m} {r}")
                cov.services.add(svc)
    literals: set[str] = set(_strings(journey.variables))
    for step in journey.steps:
        a = step.action
        if isinstance(a, UIAction):
            if a.target:
                cov.selector_ids |= set(re.findall(r"#([\w-]+)", a.target.selector))
            if a.value:
                literals.add(a.value)
        elif isinstance(a, APIAction):
            literals |= set(_strings(a.json_body))
            cov.api_fields |= {p.split(".")[-1] for p in a.captures.values()}
        for x in step.assertions:
            _assertion(cov, x, literals)
    for x in journey.final_assertions:
        _assertion(cov, x, literals)
    cov.row_keys, cov.values = rows.expand(literals)
    cov.values |= literals
    return cov


def _assertion(cov: JourneyCoverage, x, literals: set[str]) -> None:
    if isinstance(x, UIAssertion):
        cov.selector_ids |= set(re.findall(r"#([\w-]+)", x.target.selector))
    elif isinstance(x, APIAssertion):
        cov.api_fields.add(x.json_path.split(".")[-1])
    elif isinstance(x, DBAssertion):
        cov.db_columns |= {w.lower() for w in re.findall(r"[A-Za-z_]\w*", x.sql)}
        literals |= set(_strings(x.params)) | set(re.findall(r"'([^']+)'", x.sql))
