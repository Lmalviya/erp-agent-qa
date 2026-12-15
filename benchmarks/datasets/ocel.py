"""OCEL 2.0 (object-centric event log) adapter — JSON specification.

Spec: https://www.ocel-standard.org (OCEL 2.0, JSON serialisation). A log has
``objectTypes``, ``eventTypes``, ``objects`` and ``events``; events relate to
objects through qualified E2O relationships, objects to objects through O2O.

Used in M3 as a *process dependency graph* source for impact analysis: which
activities touch which business object types, and in what order per object.
"""
from __future__ import annotations

import json
import zipfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class AttributeDef(_M):
    name: str
    type: str | None = None


class TypeDef(_M):
    name: str
    attributes: list[AttributeDef] = Field(default_factory=list)


class Relationship(_M):
    object_id: str = Field(alias="objectId")
    qualifier: str


class ObjectAttribute(_M):
    name: str
    time: datetime
    value: Any


class EventAttribute(_M):
    name: str
    value: Any


class OcelObject(_M):
    id: str
    type: str
    attributes: list[ObjectAttribute] = Field(default_factory=list)
    relationships: list[Relationship] = Field(default_factory=list)


class OcelEvent(_M):
    id: str
    type: str
    time: datetime
    attributes: list[EventAttribute] = Field(default_factory=list)
    relationships: list[Relationship] = Field(default_factory=list)


class OcelLog(_M):
    object_types: list[TypeDef] = Field(alias="objectTypes")
    event_types: list[TypeDef] = Field(alias="eventTypes")
    objects: list[OcelObject]
    events: list[OcelEvent]

    # ------------------------------------------------------------------ integrity
    def integrity_errors(self, max_errors: int = 20) -> list[str]:
        """Referential checks the JSON schema alone cannot express."""
        errs: list[str] = []
        otypes = {t.name for t in self.object_types}
        etypes = {t.name for t in self.event_types}
        obj_ids = {o.id for o in self.objects}
        if len(obj_ids) != len(self.objects):
            errs.append("duplicate object ids")
        if len({e.id for e in self.events}) != len(self.events):
            errs.append("duplicate event ids")
        for o in self.objects:
            if o.type not in otypes:
                errs.append(f"object {o.id}: undeclared type {o.type!r}")
            errs += [f"object {o.id}: O2O to unknown {r.object_id!r}" for r in o.relationships if r.object_id not in obj_ids]
            if len(errs) >= max_errors:
                return errs[:max_errors]
        for e in self.events:
            if e.type not in etypes:
                errs.append(f"event {e.id}: undeclared type {e.type!r}")
            errs += [f"event {e.id}: E2O to unknown {r.object_id!r}" for r in e.relationships if r.object_id not in obj_ids]
            if len(errs) >= max_errors:
                break
        return errs[:max_errors]

    # ------------------------------------------------------------------ graphs
    def activity_object_matrix(self) -> dict[str, Counter]:
        """event type -> Counter(object type touched)."""
        otype = {o.id: o.type for o in self.objects}
        out: dict[str, Counter] = defaultdict(Counter)
        for e in self.events:
            for r in e.relationships:
                out[e.type][otype.get(r.object_id, "?")] += 1
        return dict(out)

    def object_centric_dfg(self) -> dict[str, Counter]:
        """Directly-follows graph per object type: {object_type: Counter((act_a, act_b))}."""
        otype = {o.id: o.type for o in self.objects}
        per_obj: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
        for e in self.events:
            for r in e.relationships:
                per_obj[r.object_id].append((e.time, e.type))
        dfg: dict[str, Counter] = defaultdict(Counter)
        for oid, evs in per_obj.items():
            evs.sort()
            for (_, a), (_, b) in zip(evs, evs[1:]):
                dfg[otype.get(oid, "?")][(a, b)] += 1
        return dict(dfg)


def load_ocel_json(path: str | Path, member: str | None = None) -> OcelLog:
    """Load an OCEL 2.0 JSON file, or a JSON member inside a .zip."""
    p = Path(path)
    if p.suffix == ".zip":
        with zipfile.ZipFile(p) as z:
            name = member or next(n for n in z.namelist() if n.endswith(".json"))
            raw = json.loads(z.read(name))
    else:
        raw = json.loads(p.read_text())
    return OcelLog.model_validate(raw)
