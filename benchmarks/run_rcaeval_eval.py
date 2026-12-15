"""M4 evaluation on RCAEval (RE1-OB metrics, RE3-OB traces+logs, RE3-SS logs).

Root-cause *service* localisation only: RCAEval labels the faulty service and
a fault type (cpu/mem/disk/delay/loss for RE1, code-level f1-f5 for RE3) that
does not map onto the mock ERP's QA categories, so no category accuracy is
claimed here.

Methods (fixed before running; nothing is fitted to the labels):

* RE1-OB: ``metrics`` (BARO-style robust z), ``random``.
* RE3-OB: ``traces+logs`` (primary), ``traces``, ``traces_no_callee`` (ablation),
  ``logs``, naive ``most_error_spans`` / ``most_error_logs``, ``random``.
* RE3-SS: ``logs`` (primary), naive ``most_error_logs``, ``random``.

Metrics: expected AC@1, AC@3, Avg@5 (ties broken uniformly at random; see
``erp_qa.rca.localise.expected_ac_at_k``). The evidence cited for each
top-ranked service is resolved against the case files.

    python -m benchmarks.run_rcaeval_eval [--datasets RE1-OB RE3-OB RE3-SS]
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import platform
import statistics
import time
from dataclasses import dataclass
from pathlib import Path

from benchmarks.datasets.rcaeval import RCAEvalArchive
from benchmarks.run_baseline import _git_rev
from erp_qa.rca.localise import (
    Ranking,
    expected_ac_at_k,
    expected_avg_at_5,
    fuse,
    log_localise,
    metric_localise,
    naive_log,
    naive_trace,
    trace_localise,
)

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data" / "external" / "rcaeval"
RESULTS = REPO / "benchmarks" / "results"
DEV_CASES = 2   # the first cases of each dataset were inspected while debugging the localisers


@dataclass
class _Log:
    service: str
    timestamp_ns: int
    message: str
    ref: str


def _metrics_table(a: RCAEvalArchive, c) -> tuple[list[str], list[list[float | None]], list[float]]:
    name = "data.csv" if "data.csv" in c.files else "metrics.csv"
    with a._zip.open(f"{c.dataset}/{c.case}/{c.instance}/{name}") as fh:
        rd = csv.reader(io.TextIOWrapper(fh, encoding="utf-8"))
        cols = next(rd)
        ti = cols.index("time")
        rows, times = [], []
        for r in rd:
            vals = []
            for x in r:
                try:
                    vals.append(float(x))
                except ValueError:
                    vals.append(None)
            if vals[ti] is None:
                continue
            rows.append(vals)
            times.append(vals[ti])
    return cols, rows, times


def _score(r: Ranking, truth: str) -> dict:
    ranked = r.ranked()
    return {"ac1": expected_ac_at_k(r.scores, truth, 1), "ac3": expected_ac_at_k(r.scores, truth, 3),
            "avg5": expected_avg_at_5(r.scores, truth), "top": ranked[:3], "n_candidates": len(r.scores),
            "evidence": r.evidence.get(ranked[0], []) if ranked and r.scores[ranked[0]] > 0 else []}


def run_case(a: RCAEvalArchive, c) -> dict:
    out: dict = {"case": c.case, "instance": c.instance, "truth": c.root_cause_service, "fault": c.fault,
                 "methods": {}}
    t0 = time.perf_counter()
    valid: dict[str, set] = {"span": set(), "log": set(), "metric": set()}
    if c.dataset == "RE1-OB":
        cols, rows, times = _metrics_table(a, c)
        valid["metric"] = {f"metric:{x}" for x in cols}
        m = metric_localise(cols, rows, times, c.inject_time)
        out["methods"]["metrics"] = _score(m, c.root_cause_service)
        universe = set(m.scores)
    else:
        logs = [_Log(lg.service, lg.timestamp_ns, lg.message, f"log:{lg.service}:{i}")
                for i, lg in enumerate(a.logs(c), 1)]
        valid["log"] = {lg.ref for lg in logs}
        inj_ns = c.inject_time * 1_000_000_000
        lr = log_localise(logs, inj_ns)
        out["methods"]["logs"] = _score(lr, c.root_cause_service)
        out["methods"]["most_error_logs"] = _score(naive_log(logs, inj_ns), c.root_cause_service)
        universe = set(lr.scores)
        spans = list(a.traces(c)) if c.has_traces else []
        if spans:                                   # some RE3-SS cases ship a header-only traces.csv
            valid["span"] = {s.span_id for s in spans}
            inj_us = c.inject_time * 1_000_000
            known = {lg.service for lg in logs}
            tr = trace_localise(spans, inj_us, known_services=known)
            out["methods"]["traces"] = _score(tr, c.root_cause_service)
            out["methods"]["traces_no_callee"] = _score(trace_localise(spans, inj_us, use_callee=False, known_services=known),
                                                        c.root_cause_service)
            out["methods"]["most_error_spans"] = _score(naive_trace(spans, inj_us, known), c.root_cause_service)
            both = fuse(tr, lr)
            out["methods"]["traces+logs"] = _score(both, c.root_cause_service)
            universe = set(both.scores)
            out["n_spans"] = len(spans)
        out["n_logs"] = len(logs)
    out["methods"]["random"] = _score(Ranking({k: 0.0 for k in universe}), c.root_cause_service)
    for meth in out["methods"].values():
        bad = []
        for ref in meth["evidence"]:
            kind = "metric" if ref.startswith("metric:") else "log" if ref.startswith("log:") else "span"
            if ref not in valid[kind]:
                bad.append(ref)
        meth["invalid_evidence"] = bad
    out["truth_in_candidates"] = c.root_cause_service in universe
    out["seconds"] = round(time.perf_counter() - t0, 2)
    return out


def summarise(cases: list[dict]) -> dict:
    meths = list(dict.fromkeys(m for c in cases for m in c["methods"]))
    s = {}
    for m in meths:
        rs = [c["methods"][m] for c in cases if m in c["methods"]]
        s[m] = {"n": len(rs), "ac1": round(statistics.mean(r["ac1"] for r in rs), 4),
                "ac3": round(statistics.mean(r["ac3"] for r in rs), 4),
                "avg5": round(statistics.mean(r["avg5"] for r in rs), 4),
                "evidence_refs": sum(len(r["evidence"]) for r in rs),
                "invalid_refs": sum(len(r["invalid_evidence"]) for r in rs)}
    by_fault = {}
    for f in sorted({c["fault"] for c in cases}):
        cs = [c for c in cases if c["fault"] == f]
        by_fault[f] = {m: round(statistics.mean(c["methods"][m]["ac1"] for c in cs if m in c["methods"]), 3)
                       for m in meths if all(m in c["methods"] for c in cs)}
        by_fault[f]["n"] = len(cs)
    return {"methods": s, "ac1_by_fault": by_fault,
            "truth_not_in_candidates": [f"{c['case']}/{c['instance']}" for c in cases if not c["truth_in_candidates"]]}


def render_md(res: dict) -> str:
    L = [f"# M4 RCA on RCAEval @ `{res['git_rev']}`", "", f"Generated {res['generated_at']}, wall clock "
         f"{res['wall_clock_s']} s. Service localisation only; expected AC@k with random tie-breaking. Random = all candidates tied.", ""]
    for ds, d in res["datasets"].items():
        L += [f"## {ds} ({d['n_cases']} cases)", "",
              "| method | n | AC@1 | AC@3 | Avg@5 | evidence refs | invalid |", "|---|---|---|---|---|---|---|"]
        for m, v in d["summary"]["methods"].items():
            L.append(f"| {m} | {v['n']} | {v['ac1']:.3f} | {v['ac3']:.3f} | {v['avg5']:.3f} | {v['evidence_refs']} | "
                     f"{v['invalid_refs']} |")
        L += ["", f"Excluding the {DEV_CASES} cases inspected during development:", "",
              "| method | n | AC@1 | AC@3 | Avg@5 |", "|---|---|---|---|---|"]
        for m, v in d["summary_heldout"]["methods"].items():
            L.append(f"| {m} | {v['n']} | {v['ac1']:.3f} | {v['ac3']:.3f} | {v['avg5']:.3f} |")
        L += ["", "AC@1 by fault type:", "", "```", json.dumps(d["summary"]["ac1_by_fault"], indent=1), "```"]
        if d["summary"]["truth_not_in_candidates"]:
            L.append(f"Truth service absent from the candidate set: {d['summary']['truth_not_in_candidates']}")
        L.append("")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--datasets", nargs="*", default=["RE1-OB", "RE3-OB", "RE3-SS"])
    ap.add_argument("--limit", type=int, help="first N cases per dataset (smoke runs)")
    ap.add_argument("--out", default="m4_rcaeval")
    args = ap.parse_args(argv)
    t0 = time.time()
    res: dict = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "git_rev": _git_rev(),
                 "python": platform.python_version(), "datasets": {}}
    for ds in args.datasets:
        a = RCAEvalArchive(DATA / f"{ds}.zip")
        cases = a.cases()[: args.limit] if args.limit else a.cases()
        out = []
        for i, c in enumerate(cases):
            r = run_case(a, c)
            r["split"] = "dev" if i < DEV_CASES else "heldout"
            out.append(r)
            print(f"  {ds} {c.case}/{c.instance}: " + ", ".join(
                f"{m}={v['ac1']:.2f}" for m, v in r["methods"].items()) + f"  ({r['seconds']}s)", flush=True)
        res["datasets"][ds] = {"n_cases": len(out), "summary": summarise(out),
                               "summary_heldout": summarise([r for r in out if r["split"] == "heldout"]),
                               "cases": out}
    res["wall_clock_s"] = round(time.time() - t0, 1)
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"{args.out}.json").write_text(json.dumps(res, indent=1))
    (RESULTS / f"{args.out}.md").write_text(render_md(res))
    print(render_md(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
