"""Unit tests for the RCAEval localisers (erp_qa.rca.localise)."""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from erp_qa.rca.localise import (
    Ranking,
    callee_of,
    expected_ac_at_k,
    expected_avg_at_5,
    fuse,
    log_localise,
    metric_localise,
    naive_log,
    naive_trace,
    template,
    trace_localise,
)


@dataclass
class S:
    service: str
    operation: str
    start_us: int
    duration_us: int
    status_code: str | None
    span_id: str


@dataclass
class L:
    service: str
    timestamp_ns: int
    message: str
    ref: str


def test_callee_parsing():
    svcs = {"adservice", "frontend"}
    assert callee_of("hipstershop.AdService/GetAds", svcs) == "adservice"
    assert callee_of("grpc.health.v1.Health/Check", svcs) is None
    assert callee_of("frontend", svcs) is None


def _spans(err_after=50):
    out, i = [], 0
    for t in range(200):
        i += 1
        bad = t >= 100 and t < 100 + err_after
        out.append(S("frontend", "hipstershop.AdService/GetAds", t * 1000, 500 if not bad else 5000,
                     "14.0" if bad else "0.0", f"{i:016x}"))
        out.append(S("frontend", "frontend", t * 1000, 900, None, f"{i + 10_000:016x}"))
    return out


def test_error_on_caller_span_blames_silent_callee():
    r = trace_localise(_spans(), inject_us=100_000, known_services={"adservice"})
    assert r.ranked()[0] == "adservice"
    assert all(len(x) == 16 for x in r.evidence["adservice"])
    r2 = trace_localise(_spans(), inject_us=100_000, use_callee=False, known_services={"adservice"})
    assert r2.ranked()[0] == "frontend"
    assert naive_trace(_spans(), 100_000, {"adservice"}).ranked()[0] == "frontend"


def test_template_masks_variables():
    assert template('failed to send to "a@b.com": code = 14 id 0123456789abcdef') == \
        template('failed to send to "x@y.org": code = 7 id fedcba9876543210')


def test_log_localiser_uses_novel_errors_mentions_and_volume_drop():
    logs, n = [], 0

    def add(svc, t, msg):
        nonlocal n
        n += 1
        logs.append(L(svc, t, msg, f"log:{svc}:{n}"))
    for t in range(100):
        add("frontend", t, "request started")
        add("orders", t, "order created id 1")
        add("frontend", t, "warning: retry budget 3")          # pre-existing noise
        if t < 50:
            add("carts", t, "cart updated")
    for t in range(50, 100):
        add("frontend", t, "error calling carts: connection refused")
    r = log_localise(logs, inject_ns=50, min_pre_volume=20)
    assert r.ranked()[0] == "carts"                             # mentioned + went quiet
    assert naive_log(logs, 50).ranked()[0] == "frontend"


def test_metric_localiser_robust_z():
    cols = ["time", "a_cpu", "b_cpu", "b_mem"]
    rows, times = [], []
    for t in range(100):
        rows.append([t, 10 + (t % 3), 5 + (t % 2), 100 + (40 if t >= 60 else 0) + (t % 4)])
        times.append(t)
    r = metric_localise(cols, rows, times, inject_s=60)
    assert r.ranked()[0] == "b" and r.evidence["b"] == ["metric:b_mem"]


@pytest.mark.parametrize("scores,truth,k,exp", [
    ({"a": 2, "b": 1, "c": 1, "d": 0}, "b", 1, 0.0),
    ({"a": 2, "b": 1, "c": 1, "d": 0}, "b", 2, 0.5),
    ({"a": 2, "b": 1, "c": 1, "d": 0}, "b", 3, 1.0),
    ({"a": 0, "b": 0, "c": 0, "d": 0}, "c", 1, 0.25),
    ({"a": 1}, "zz", 1, 0.0)])
def test_expected_ac_at_k_is_tie_aware(scores, truth, k, exp):
    assert expected_ac_at_k(scores, truth, k) == pytest.approx(exp)


def test_avg5_and_fuse():
    assert expected_avg_at_5({"a": 3, "b": 2}, "b") == pytest.approx(0.8)
    f = fuse(Ranking({"a": 10, "b": 5}), Ranking({"a": 0, "b": 1}))
    assert f.scores == {"a": 1.0, "b": 1.5}
