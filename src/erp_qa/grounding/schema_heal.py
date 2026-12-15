"""API schema-drift healing for JSON-path lookups (M3).

The last-known-good (LKG) contract is *learned from passing runs on the clean
system*: for every JSON path a journey reads, the keys and JSON types of the
parent object are recorded. When a later lookup finds the key missing, the
healer may remap it to a key that

  * did not exist in the LKG contract (it is new), and
  * has the same JSON type as the missing key had, and
  * is the *only* such key.

Otherwise the lookup stays inconclusive. The remap changes only *where the
value is read*; the comparison against the expected value is the unchanged,
strict deterministic one - so a renamed field carrying a wrong value still
FAILS (see ADR-002).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from erp_qa.core.schemas import GroundingRecord


def _jtype(v: Any) -> str:
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    if v is None:
        return "null"
    return {str: "string", list: "array", dict: "object"}.get(type(v), "unknown")


def _split(path: str) -> list[str]:
    return [p for p in path.split(".") if p != ""]


def _get(obj: Any, parts: list[str]) -> Any:
    for p in parts:
        obj = obj[int(p)] if isinstance(obj, list) else obj[p]
    return obj


def _norm(parts: list[str]) -> str:
    return ".".join("*" if re.fullmatch(r"\d+", p) else p for p in parts)


class ContractStore:
    def __init__(self, path: Path | None = None):
        self.path = path
        self.contracts: dict[str, dict[str, str]] = {}
        if path and path.exists():
            self.contracts = json.loads(path.read_text())
        self.learning = False
        self._records: list[GroundingRecord] = []

    @staticmethod
    def key(service: str, url_template: str, json_path: str) -> str:
        return f"{service} {url_template.split('?')[0]} :: {_norm(_split(json_path)[:-1]) or '$'}"

    def save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.contracts, indent=2, sort_keys=True))

    def drain(self) -> list[GroundingRecord]:
        out, self._records = self._records, []
        return out

    # ------------------------------------------------------------------ learn
    def learn(self, service: str, url_template: str, json_path: str, body: Any) -> None:
        if not self.learning:
            return
        parent = _get(body, _split(json_path)[:-1])
        if isinstance(parent, dict):
            shape = {k: _jtype(v) for k, v in parent.items()}
            k = self.key(service, url_template, json_path)
            if k in self.contracts and self.contracts[k] != shape:
                # unstable shape on the clean system -> never heal against it
                self.contracts[k] = {"__unstable__": "true"}
            else:
                self.contracts.setdefault(k, shape)

    # ------------------------------------------------------------------ heal
    def lookup(self, service: str, url_template: str, json_path: str, body: Any) -> tuple[Any, str | None]:
        """Return (value, healed_description). Raises KeyError/IndexError if the
        path is missing and cannot be healed unambiguously."""
        parts = _split(json_path)
        try:
            value = _get(body, parts)
            self.learn(service, url_template, json_path, body)
            return value, None
        except (KeyError, IndexError) as original:
            t0 = time.perf_counter()
            missing = parts[-1]
            contract = self.contracts.get(self.key(service, url_template, json_path))
            try:
                parent = _get(body, parts[:-1])
            except (KeyError, IndexError, ValueError, TypeError):
                raise original
            reason = None
            if not contract or "__unstable__" in contract:
                reason = "no stable last-known-good contract"
            elif not isinstance(parent, dict):
                reason = "parent is not an object"
            elif missing not in contract:
                reason = f"{missing!r} was never part of the contract"
            if reason is None:
                new_keys = [k for k in parent if k not in contract]
                same_type = [k for k in new_keys if _jtype(parent[k]) == contract[missing]]
                if len(same_type) == 1:
                    new = same_type[0]
                    desc = f"api_field:{missing}->{new}"
                    self._records.append(GroundingRecord(
                        purpose="api_field", intent=f"{service} {url_template} {json_path}", selector=json_path,
                        tier=1, method="field_remap", healed=True, confidence=1.0, candidates=len(new_keys),
                        chosen=".".join(parts[:-1] + [new]), latency_ms=_ms(t0), tier1_latency_ms=_ms(t0)))
                    return parent[new], desc
                reason = (f"{len(same_type)} new keys of type {contract[missing]} "
                          f"(new keys: {sorted(new_keys)})")
            self._records.append(GroundingRecord(
                purpose="api_field", intent=f"{service} {url_template} {json_path}", selector=json_path,
                tier=None, method="unresolved", candidates=0, tier2_detail=reason,
                latency_ms=_ms(t0), tier1_latency_ms=_ms(t0)))
            raise KeyError(f"{missing} ({reason})") from original


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 3)
