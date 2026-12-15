"""Runner configurations compared in M3/M5.

* ``static``   - literal selectors / JSON paths (the M2 baseline).
* ``dom_only`` - Tier-1 grounder + API contract healing, Tier 2 disabled.
* ``hybrid``   - Tier-1 grounder, Tier-2 VLM fallback below the threshold.

All three share the same deterministic ``AssertionEngine``: the configuration
changes how elements/fields are *located*, never how outcomes are judged.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from erp_qa.core.sandbox import Sandbox
from erp_qa.core.schemas import GroundingRecord, JourneyRunResult
from erp_qa.execution.journey_executor import JourneyExecutor, StaticSelectorResolver
from erp_qa.grounding.grounder import HybridGrounder
from erp_qa.grounding.schema_heal import ContractStore
from erp_qa.grounding.tier2 import ClaudeTier2, NullTier2

CONFIGS = ("static", "dom_only", "hybrid")


def make_executor(sandbox: Sandbox, config: str, *, contracts_path: Path | None = None,
                  threshold: float = 0.5, headless: bool = True, tier2=None) -> JourneyExecutor:
    if config == "static":
        return JourneyExecutor(sandbox, resolver=StaticSelectorResolver(), headless=headless)
    contracts = ContractStore(contracts_path)
    if config == "dom_only":
        grounder = HybridGrounder(NullTier2(), threshold=threshold)
    elif config == "hybrid":
        grounder = HybridGrounder(tier2 or ClaudeTier2(), threshold=threshold)
    else:
        raise ValueError(f"unknown config {config!r}; expected one of {CONFIGS}")
    return JourneyExecutor(sandbox, resolver=grounder, headless=headless, contracts=contracts)


def grounding_records(res: JourneyRunResult) -> list[GroundingRecord]:
    return [g for s in res.steps for g in s.grounding] + list(res.final_grounding)


def routing_summary(results: list[JourneyRunResult]) -> dict:
    """Exact Tier-1/Tier-2 routing counts and latencies over many runs."""
    recs = [g for r in results for g in grounding_records(r)]
    ui = [g for g in recs if g.purpose != "api_field"]
    lat1 = sorted(g.tier1_latency_ms for g in ui)
    healed_lat = sorted(g.latency_ms for g in ui if g.healed)
    return {
        "decisions": len(recs),
        "by_tier": dict(Counter("unresolved" if g.tier is None else f"tier{g.tier}" for g in recs)),
        "by_method": dict(Counter(g.method for g in recs)),
        "tier2_status": dict(Counter(g.tier2 for g in recs)),
        "healed": sum(g.healed for g in recs),
        "tier1_latency_ms_p50": _pct(lat1, 50), "tier1_latency_ms_p95": _pct(lat1, 95),
        "healed_latency_ms_p50": _pct(healed_lat, 50), "healed_latency_ms_p95": _pct(healed_lat, 95),
        "tier2_tokens_in": sum(g.tokens_in for g in recs), "tier2_tokens_out": sum(g.tokens_out for g in recs),
    }


def _pct(xs: list[float], p: int) -> float | None:
    if not xs:
        return None
    k = max(0, min(len(xs) - 1, round(p / 100 * (len(xs) - 1))))
    return round(xs[k], 2)
