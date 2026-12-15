"""Impact analysis: rank journeys by how likely a change affects them (M3).

Signals (all deterministic; weights below are the whole model):
* code change in function F of service S -> routes whose handler reaches F
  (static call graph) intersected with routes the journey hit at runtime;
  plus identifiers on the changed lines matching values / API fields / DB
  columns the journey uses (e.g. the constant "GST" vs a GST-region customer).
* template change -> UI routes rendering it (static map) visited by the journey;
  plus changed element ids the journey's selectors reference.
* data change -> affected primary keys referenced (directly or one hop away)
  by the journey; a weak link if the journey merely touches that service.
* process propagation (optional, OCEL DFG): among journeys that hit a changed
  route, prefer those that also reach more process steps downstream of it.

``select()`` returns every journey with a non-zero score (the safe subset);
``rank()`` orders all journeys for Recall@K.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from erp_qa.impact.coverage import JourneyCoverage
from erp_qa.impact.manifest import ChangeManifest
from erp_qa.impact.process_graph import ROUTE_ACTIVITY, ProcessGraph
from erp_qa.impact.static_map import ServiceMap

W = {"route": 0.6, "ident": 0.3, "page": 0.4, "element": 0.5, "row": 0.9, "service": 0.1, "process": 0.1}


@dataclass
class Impact:
    journey_id: str
    score: float
    reasons: list[str] = field(default_factory=list)


class ImpactAgent:
    def __init__(self, coverage: dict[str, JourneyCoverage], maps: dict[str, ServiceMap],
                 process: ProcessGraph | None = None):
        self.cov = coverage
        self.maps = maps
        self.process = process

    def score(self, m: ChangeManifest, c: JourneyCoverage) -> Impact:
        s, why = 0.0, []
        for cc in m.code:
            sm = self.maps.get(cc.service)
            routes = {f"{cc.service} {r}" for r in (sm.routes_reaching(cc.function) if sm else set())}
            hit = routes & c.routes
            if hit:
                s += W["route"]
                why.append(f"route {sorted(hit)[0]} reaches {cc.function}()")
                if self.process:
                    down = set().union(*(self.process.downstream(ROUTE_ACTIVITY[r]) for r in hit if r in ROUTE_ACTIVITY))
                    reached = self.process.activities_of(c.routes) & down
                    if down:
                        s += W["process"] * len(reached) / len(down)
                        if reached:
                            why.append(f"reaches downstream {sorted(reached)}")
            idents = {i for i in cc.identifiers if len(i) > 1}
            ih = idents & (c.values | c.api_fields | c.db_columns)
            if ih and (hit or cc.service in c.services):
                s += W["ident"]
                why.append(f"uses {sorted(ih)}")
        for tc in m.templates:
            sm = self.maps.get(tc.service)
            pages = {f"{tc.service} {r}" for r in (sm.routes_rendering(tc.file) if sm else set())} & c.routes
            if pages:
                s += W["page"]
                why.append(f"visits {sorted(pages)[0]} ({tc.file})")
            eh = set(tc.element_ids) & c.selector_ids
            if eh:
                s += W["element"]
                why.append(f"targets #{sorted(eh)[0]}")
        for dc in m.data:
            kh = set(dc.keys) & c.row_keys
            if kh:
                s += W["row"]
                why.append(f"references {dc.table} row {sorted(kh)[0]}")
            elif dc.service in c.services:
                s += W["service"]
                why.append(f"touches {dc.service}")
        return Impact(c.journey_id, round(s, 4), why)

    def rank(self, m: ChangeManifest) -> list[Impact]:
        out = [self.score(m, c) for c in self.cov.values()]
        out.sort(key=lambda i: (-i.score, i.journey_id))
        return out

    def select(self, m: ChangeManifest) -> list[Impact]:
        return [i for i in self.rank(m) if i.score > 0]


# --------------------------------------------------------------------------- baselines
def keyword_scores(m: ChangeManifest, coverage: dict[str, JourneyCoverage]) -> dict[str, float]:
    """Token overlap between the manifest and the raw journey YAML."""
    import re
    mt = m.tokens()
    out = {}
    for jid, c in coverage.items():
        jt = {w.lower() for w in re.split(r"[^A-Za-z0-9-]+", c.text) if len(w) > 2}
        jt |= {x for w in jt for x in w.split("-") if len(x) > 2}
        out[jid] = float(len(mt & jt))
    return out


# --------------------------------------------------------------------------- metrics
def expected_recall_at_k(scores: dict[str, float], relevant: set[str], k: int, *, shuffles: int = 0,
                         seed: int = 0) -> float:
    """Recall@K with *ties broken uniformly at random* (exact expectation).

    A ranking that gives many journeys the same score gets no credit for an
    arbitrary (e.g. alphabetical) tie order.
    """
    if not relevant:
        return float("nan")
    groups: dict[float, list[str]] = {}
    for j, s in scores.items():
        groups.setdefault(s, []).append(j)
    taken, exp_hits = 0, 0.0
    for s in sorted(groups, reverse=True):
        g = groups[s]
        if taken >= k:
            break
        slots = min(k - taken, len(g))
        rel = sum(j in relevant for j in g)
        exp_hits += rel * slots / len(g)
        taken += slots
    return exp_hits / len(relevant)


def expected_precision_at_k(scores: dict[str, float], relevant: set[str], k: int) -> float:
    return expected_recall_at_k(scores, relevant, k) * len(relevant) / k


def random_recall_at_k(n: int, relevant: int, k: int, *, seeds: int = 1000, rng_seed: int = 0) -> tuple[float, float]:
    """Monte-Carlo mean and std of Recall@K for a uniformly random ordering."""
    rng = random.Random(rng_seed)
    items = list(range(n))
    vals = []
    for _ in range(seeds):
        rng.shuffle(items)
        vals.append(sum(1 for x in items[:k] if x < relevant) / relevant)
    mu = sum(vals) / len(vals)
    sd = (sum((v - mu) ** 2 for v in vals) / len(vals)) ** 0.5
    return mu, sd
