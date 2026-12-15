"""Change manifest: what a commit / migration changed, as the impact agent sees it.

A manifest describes *code and data*, never tests: it must be producible from a
diff alone (``benchmarks/change_manifests.py`` derives them mechanically from
source). The impact agent maps it onto journeys.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CodeChange(_M):
    service: str
    file: str
    function: str = Field(description="Enclosing function of the changed lines")
    identifiers: list[str] = Field(default_factory=list,
                                   description="String constants / names appearing in the changed lines")


class TemplateChange(_M):
    service: str = "ui"
    file: str = Field(description="Template file name, e.g. new_order.html")
    element_ids: list[str] = Field(default_factory=list, description="id / data-testid / name values on changed lines")
    identifiers: list[str] = Field(default_factory=list)


class DataChange(_M):
    service: str
    table: str
    op: str
    keys: list[str] = Field(default_factory=list, description="Primary-key values of the affected rows")
    columns: list[str] = Field(default_factory=list)


class ChangeManifest(_M):
    change_id: str
    code: list[CodeChange] = Field(default_factory=list)
    templates: list[TemplateChange] = Field(default_factory=list)
    data: list[DataChange] = Field(default_factory=list)

    def tokens(self) -> set[str]:
        """Bag of words for the keyword baseline."""
        import re
        words: list[str] = []
        for c in self.code:
            words += [c.service, c.file, c.function, *c.identifiers]
        for t in self.templates:
            words += [t.file, *t.element_ids, *t.identifiers]
        for d in self.data:
            words += [d.service, d.table, *d.keys, *d.columns]
        out: set[str] = set()
        for w in words:
            out |= {x.lower() for x in re.split(r"[^A-Za-z0-9]+", w) if len(x) > 2}
            out.add(w.lower())
        return out
