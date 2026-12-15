"""Reference-data probe: which master-data rows differ from the known-good baseline?

A 4xx such as ``billing: unknown tax region IN-XX`` is raised by billing, but
the defect can be billing's own rate table (row deleted) *or* the CRM customer
record that supplied the region (value corrupted). The spans are identical in
both cases. This probe answers the question an engineer would ask next:
"who changed the data this error is about?"

It compares each service's *reference* tables (those that already hold rows in
the baseline snapshot: customers, products, tax_rates) against the snapshot,
read-only. In production the same question is answered by a master-data audit
log; the sandbox has a baseline snapshot instead (see ADR-003 for the
assumption and the ablation that turns this probe off).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from erp_qa.core.sandbox import Sandbox


@dataclass(frozen=True)
class RowDiff:
    service: str
    table: str
    key: str                       # primary-key value (as text)
    kind: str                      # deleted | inserted | changed
    column: str | None = None      # for 'changed'
    before: Any = None
    after: Any = None

    @property
    def ref(self) -> str:
        col = f".{self.column}" if self.column else ""
        return f"db_diff:{self.service}.{self.table}[{self.key}]{col}:{self.kind}"

    @property
    def quote(self) -> str:
        if self.kind == "changed":
            return f"{self.table}[{self.key}].{self.column}: {self.before!r} -> {self.after!r}"
        return f"{self.table}[{self.key}] {self.kind}"

    def mentions(self, value: str) -> bool:
        """Does this diff concern the data key ``value``?  A deleted/inserted row
        whose key is ``value``, or a changed cell whose new value is ``value``."""
        if self.kind in ("deleted", "inserted"):
            return self.key == value
        return str(self.after) == value


def _ro(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _pk(conn: sqlite3.Connection, table: str) -> list[str]:
    cols = conn.execute(f"PRAGMA table_info({table})").fetchall()
    pk = [c["name"] for c in sorted(cols, key=lambda c: c["pk"]) if c["pk"]]
    return pk or ["rowid"]


class ReferenceDataProbe:
    def __init__(self, sb: Sandbox):
        self.sb = sb

    def diffs(self) -> list[RowDiff]:
        out: list[RowDiff] = []
        for svc, info in sorted(self.sb.services.items()):
            if not (info.db_path and info.baseline_snapshot):
                continue
            base, cur = _ro(info.baseline_snapshot), _ro(info.db_path)
            try:
                tables = [r[0] for r in base.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
                for t in tables:
                    if not base.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone():
                        continue                     # transactional table (empty at baseline)
                    pk = _pk(base, t)
                    sel = f"SELECT {', '.join(pk)} AS __k, * FROM {t}" if len(pk) == 1 else None
                    if sel is None:
                        continue                     # composite keys: not present in this schema
                    b = {str(r["__k"]): dict(r) for r in base.execute(sel)}
                    c = {str(r["__k"]): dict(r) for r in cur.execute(sel)}
                    for k in sorted(b.keys() - c.keys()):
                        out.append(RowDiff(svc, t, k, "deleted"))
                    for k in sorted(c.keys() - b.keys()):
                        out.append(RowDiff(svc, t, k, "inserted"))
                    for k in sorted(b.keys() & c.keys()):
                        for col, v in b[k].items():
                            if col != "__k" and c[k].get(col) != v:
                                out.append(RowDiff(svc, t, k, "changed", col, v, c[k].get(col)))
            finally:
                base.close()
                cur.close()
        return out
