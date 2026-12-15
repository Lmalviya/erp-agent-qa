"""Service localisers for external microservice benchmarks (RCAEval, M4).

The mock-ERP agent (``rca_agent``) relies on QA context (assertions, grounding,
master data) that RCAEval cases do not have. What carries over is the trace /
log reasoning, re-implemented here over plain records so it runs on RCAEval's
traces.csv / logs.csv / metrics:

* **traces**: an error span blames the *callee* named in its operation
  (``hipstershop.AdService/GetAds`` -> ``adservice``) when that is another
  service: in RE3 the faulty callee often emits nothing, only its callers see
  the error (the same "surface is not the root" idea as origin errors in the
  mock ERP). Error-rate increase after the injection time, plus a latency
  shift per callee.
* **logs**: post-injection error lines whose *template* never appeared before
  injection, attributed to the emitter and to any service the line names,
  plus the drop in a service's log volume (crashed services go quiet).
* **metrics**: BARO-style robust z-score per metric column (median / IQR of
  the pre-injection window), service score = its worst column.

All scores are fixed formulas chosen before looking at the evaluation results
(no fitting to RCAEval labels). Every localiser returns a ranking plus the
span ids / log rows / metric columns it used, so the same evidence checks apply.
"""
from __future__ import annotations

import math
import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

ERROR_WORDS = re.compile(r"\b(error|errors|exception|fail|failed|failure|fatal|severe|panic|traceback|refused|"
                         r"unavailable|timeout|timed out|warn|warning)\b", re.IGNORECASE)
_MASKS = [(re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE), "<uuid>"),
          (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"), "<email>"),
          (re.compile(r"\b(0x)?[0-9a-f]{12,}\b", re.IGNORECASE), "<hex>"),
          (re.compile(r"\"[^\"]*\""), "<str>"),
          (re.compile(r"\d+(\.\d+)?"), "<n>")]


def template(msg: str) -> str:
    t = msg.strip().splitlines()[0] if msg.strip() else ""
    for rx, rep in _MASKS:
        t = rx.sub(rep, t)
    return t[:160].lower()


@dataclass
class Ranking:
    scores: dict[str, float]
    evidence: dict[str, list[str]] = field(default_factory=dict)   # service -> refs used

    def ranked(self) -> list[str]:
        return sorted(self.scores, key=lambda s: (-self.scores[s], s))


def _norm(d: dict[str, float]) -> dict[str, float]:
    m = max(d.values(), default=0.0)
    return {k: (v / m if m > 0 else 0.0) for k, v in d.items()}


def fuse(*rankings: Ranking, universe: Iterable[str] = ()) -> Ranking:
    """Sum of max-normalised scores; evidence lists are merged."""
    keys = set(universe)
    for r in rankings:
        keys |= set(r.scores)
    out = Ranking({k: 0.0 for k in keys})
    for r in rankings:
        for k, v in _norm(r.scores).items():
            out.scores[k] += v
        for k, refs in r.evidence.items():
            out.evidence.setdefault(k, []).extend(refs)
    return out


# ---------------------------------------------------------------- traces
def _status_is_error(code: str | None) -> bool:
    if code in (None, ""):
        return False
    try:
        c = float(code)
    except ValueError:
        return True
    return c != 0 and not (200 <= c < 400)


def callee_of(operation: str, services: set[str]) -> str | None:
    """'hipstershop.AdService/GetAds' -> 'adservice' if that service exists."""
    if "/" not in operation:
        return None
    svc = operation.split("/", 1)[0].rsplit(".", 1)[-1].lower()
    return svc if svc in services else None


def trace_localise(spans: list, inject_us: int, *, use_callee: bool = True, use_latency: bool = True,
                   known_services: Iterable[str] = (), max_refs: int = 3) -> Ranking:
    """``spans``: objects with service, operation, start_us, duration_us, status_code, span_id.
    ``known_services``: services seen elsewhere in the case (e.g. its logs). A callee
    that emits no spans of its own (uninstrumented, or crashed) can still be blamed
    when an operation names it."""
    services = {s.service for s in spans} | set(known_services)
    if not spans:
        return Ranking({})
    t_lo = min(s.start_us for s in spans)
    t_hi = max(s.start_us for s in spans)
    pre_dur = max(inject_us - t_lo, 1) / 1e6
    post_dur = max(t_hi - inject_us, 1) / 1e6
    pre_err, post_err = Counter(), Counter()
    refs: dict[str, list[str]] = defaultdict(list)
    lat_pre, lat_post = defaultdict(list), defaultdict(list)
    for s in spans:
        callee = callee_of(s.operation, services) if use_callee else None
        blamed = callee if callee and callee != s.service else s.service
        post = s.start_us >= inject_us
        if _status_is_error(s.status_code):
            (post_err if post else pre_err)[blamed] += 1
            if post and len(refs[blamed]) < max_refs:
                refs[blamed].append(s.span_id)
        if use_latency and callee and callee != s.service:
            (lat_post if post else lat_pre)[callee].append(s.duration_us)
    err = {k: max(0.0, post_err[k] / post_dur - pre_err[k] / pre_dur) for k in services}
    rank = Ranking(err, {k: v for k, v in refs.items()})
    if use_latency:
        lat = {}
        for k in services:
            a, b = lat_pre.get(k), lat_post.get(k)
            if a and b and len(a) >= 10 and len(b) >= 10:
                lat[k] = max(0.0, math.log(max(statistics.median(b), 1) / max(statistics.median(a), 1)))
            else:
                lat[k] = 0.0
        rank = fuse(rank, Ranking(lat), universe=services)
    return rank


def naive_trace(spans: list, inject_us: int, known_services: Iterable[str] = ()) -> Ranking:
    """Most error spans after injection, by emitting service (no callee attribution, no baseline rate)."""
    c = Counter(s.service for s in spans if s.start_us >= inject_us and _status_is_error(s.status_code))
    return Ranking({k: float(c.get(k, 0)) for k in {s.service for s in spans} | set(known_services)})


# ---------------------------------------------------------------- logs
def _mentions(text: str, services: set[str]) -> set[str]:
    low = text.lower()
    out = set()
    for s in services:
        for v in {s, s.replace("-", ""), s.replace("-", "_")}:
            if len(v) >= 4 and re.search(rf"(?<![a-z0-9]){re.escape(v)}", low):
                out.add(s)
    return out


def log_localise(logs: list, inject_ns: int, *, min_pre_volume: int = 20, max_refs: int = 3) -> Ranking:
    """``logs``: objects with service, timestamp_ns, message, ref."""
    if not logs:
        return Ranking({})
    services = {lg.service for lg in logs}
    t_lo = min(lg.timestamp_ns for lg in logs)
    t_hi = max(lg.timestamp_ns for lg in logs)
    pre_dur = max(inject_ns - t_lo, 1) / 1e9
    post_dur = max(t_hi - inject_ns, 1) / 1e9
    seen: dict[str, set[str]] = defaultdict(set)
    vol_pre, vol_post = Counter(), Counter()
    for lg in logs:
        if lg.timestamp_ns < inject_ns:
            seen[lg.service].add(template(lg.message))
            vol_pre[lg.service] += 1
        else:
            vol_post[lg.service] += 1
    novel, mention = Counter(), Counter()
    refs: dict[str, list[str]] = defaultdict(list)
    for lg in logs:
        if lg.timestamp_ns < inject_ns or not ERROR_WORDS.search(lg.message):
            continue
        if template(lg.message) in seen[lg.service]:
            continue
        novel[lg.service] += 1
        if len(refs[lg.service]) < max_refs:
            refs[lg.service].append(lg.ref)
        for m in _mentions(lg.message, services) - {lg.service}:
            mention[m] += 1
            if len(refs[m]) < max_refs:
                refs[m].append(lg.ref)
    drop = {}
    for s in services:
        if vol_pre[s] >= min_pre_volume:
            drop[s] = max(0.0, 1.0 - (vol_post[s] / post_dur) / (vol_pre[s] / pre_dur))
        else:
            drop[s] = 0.0
    r = fuse(Ranking({k: float(novel.get(k, 0)) for k in services}),
             Ranking({k: float(mention.get(k, 0)) for k in services}), universe=services)
    for s in services:
        r.scores[s] += drop[s]
    r.evidence = dict(refs)
    return r


def naive_log(logs: list, inject_ns: int) -> Ranking:
    """Most error-keyword log lines after injection (raw count, no pre-injection comparison)."""
    c = Counter(lg.service for lg in logs if lg.timestamp_ns >= inject_ns and ERROR_WORDS.search(lg.message))
    return Ranking({k: float(c.get(k, 0)) for k in {lg.service for lg in logs}})


# ---------------------------------------------------------------- metrics
def _iqr(xs: list[float]) -> float:
    q = statistics.quantiles(xs, n=4) if len(xs) >= 4 else [0, 0, 0]
    return q[2] - q[0]


def metric_localise(columns: list[str], rows: list[list[float | None]], times: list[float],
                    inject_s: float, *, exclude=("time",)) -> Ranking:
    """BARO-style: per column robust z = max |x - median_pre| / IQR_pre (IQR 0 -> 1, as sklearn's
    RobustScaler); service = text before the first '_' of the column; score = worst column."""
    scores: dict[str, float] = {}
    best: dict[str, str] = {}
    for j, col in enumerate(columns):
        svc = col.split("_", 1)[0]
        if svc in exclude or "_" not in col:
            continue
        pre = [r[j] for r, t in zip(rows, times) if t < inject_s and r[j] is not None]
        post = [r[j] for r, t in zip(rows, times) if t >= inject_s and r[j] is not None]
        if len(pre) < 4 or not post:
            continue
        med = statistics.median(pre)
        scale = _iqr(pre) or 1.0
        z = max(abs(x - med) for x in post) / scale
        if z > scores.get(svc, -1.0):
            scores[svc], best[svc] = z, col
    return Ranking(scores, {k: [f"metric:{v}"] for k, v in best.items()})


# ---------------------------------------------------------------- metrics of a ranking
def expected_ac_at_k(scores: dict[str, float], truth: str, k: int) -> float:
    """AC@k with ties broken uniformly at random (expected value), so an
    all-zero ranking scores exactly like random guessing. A truth service that
    is not among the candidates scores 0."""
    if truth not in scores:
        return 0.0
    st = scores[truth]
    higher = sum(1 for v in scores.values() if v > st)
    tied = sum(1 for v in scores.values() if v == st)
    if higher >= k:
        return 0.0
    if higher + tied <= k:
        return 1.0
    return (k - higher) / tied


def expected_avg_at_5(scores: dict[str, float], truth: str) -> float:
    return sum(expected_ac_at_k(scores, truth, k) for k in range(1, 6)) / 5
