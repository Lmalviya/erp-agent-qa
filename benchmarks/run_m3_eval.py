"""M3: static baseline vs DOM-only (Tier 1) vs hybrid (Tier 1 + Tier 2) under drift and faults.

    python -m mock_erp up --detach
    python -m benchmarks.run_m3_eval [--configs static dom_only hybrid] [--hybrid-scope drift]

Protocol (all numbers come from this run):
1. Contract calibration: the clean golden suite is run once with API-contract
   learning on (results not counted) -> var/m3_contracts.json.
2. Each configuration runs every journey on the clean system (x clean-repeats)
   and once under every mutation (reset + inject before each run).
3. Ground truth (``harness.exposed``) decides which runs a mutation touches.
   Held-out mutations (written after the grounder freeze) are reported apart.

Outputs: benchmarks/results/m3_eval.{json,md}
"""
from __future__ import annotations

import argparse
import json
import math
import platform
import time
from collections import Counter, defaultdict
from pathlib import Path

from benchmarks.harness import SandboxControl, exposed, journey_facts, mutations
from benchmarks.run_baseline import _git_rev
from erp_qa.core.sandbox import Sandbox
from erp_qa.execution.runner import grounding_records, make_executor
from erp_qa.journeys.loader import load_journeys

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "benchmarks" / "results"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value for b vs c discordant pairs."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * p)


def _rate(k: int, n: int) -> dict:
    return {"k": k, "n": n, "rate": round(k / n, 4) if n else None, "wilson95": wilson(k, n)}


def pct(xs: list[float], p: int):
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[max(0, min(len(xs) - 1, round(p / 100 * (len(xs) - 1))))], 2)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--journeys", default=str(REPO / "journeys" / "golden"))
    ap.add_argument("--configs", nargs="*", default=["static", "dom_only", "hybrid"])
    ap.add_argument("--hybrid-scope", choices=["drift", "all"], default="drift",
                    help="hybrid differs from dom_only only when Tier 2 runs; by default it is run on clean + drift")
    ap.add_argument("--clean-repeats", type=int, default=2)
    ap.add_argument("--threshold", type=float, default=0.5)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--out", default="m3_eval")
    args = ap.parse_args(argv)

    sb = Sandbox.load(args.manifest)
    ctl = SandboxControl(sb)
    journeys = load_journeys(args.journeys)
    facts = {j.journey_id: journey_facts(j) for j in journeys}
    muts = [m for m in mutations() if not args.only or m.id in args.only]
    contracts_path = REPO / "var" / "m3_contracts.json"
    t_start = time.time()

    # ---------------------------------------------------------------- 1. contract calibration (clean only)
    if contracts_path.exists():
        contracts_path.unlink()
    with make_executor(sb, "dom_only", contracts_path=contracts_path, threshold=args.threshold) as ex:
        ex.contracts.learning = True
        cal = [ex.run(j).status.value for j in journeys]
        ex.contracts.learning = False
        ex.contracts.save()
    print(f"contract calibration: {dict(Counter(cal))}, {len(json.loads(contracts_path.read_text()))} contracts",
          flush=True)

    runs: list[dict] = []
    for cfg in args.configs:
        cfg_muts = muts if not (cfg == "hybrid" and args.hybrid_scope == "drift") else [
            m for m in muts if m.behavior_preserving]
        with make_executor(sb, cfg, contracts_path=contracts_path, threshold=args.threshold) as ex:
            states = [("clean", None, r) for r in range(args.clean_repeats)] + [(m.id, m.id, 0) for m in cfg_muts]
            for state, mid, rep in states:
                for j in journeys:
                    ctl.reset()
                    if mid:
                        ctl.apply(mid)
                    res = ex.run(j, reset=False)
                    grs = grounding_records(res)
                    err = next((s.error for s in res.steps if s.error), None)
                    runs.append({
                        "config": cfg, "state": state, "repeat": rep, "journey_id": j.journey_id,
                        "status": res.status.value, "duration_ms": res.duration_ms, "run_id": res.run_id,
                        "first_error": err[:200] if err else None,
                        "failed_assertions": [a.assertion_id for a in res.failed_assertions],
                        "healed_assertions": [f"{a.assertion_id}:{a.healed}" for s in res.steps for a in s.assertions
                                              if a.healed] + [f"{a.assertion_id}:{a.healed}"
                                                              for a in res.final_assertions if a.healed],
                        "step_latency_ms": [s.latency_ms for s in res.steps if s.status.value != "skipped"],
                        "grounding": [g.model_dump(exclude_defaults=True) for g in grs],
                    })
                print(f"  {cfg:<9} {state:<38} r{rep}: "
                      f"{dict(Counter(r['status'] for r in runs if r['config'] == cfg and r['state'] == state and r['repeat'] == rep))}",
                      flush=True)
    ctl.reset()
    leftover = {k: v for k, v in ctl.active().items() if v}

    # ---------------------------------------------------------------- 2. summarise
    mut_by_id = {m.id: m for m in muts}
    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "git_rev": _git_rev(),
        "python": platform.python_version(), "journeys": len(journeys), "clean_repeats": args.clean_repeats,
        "threshold": args.threshold, "configs": args.configs, "hybrid_scope": args.hybrid_scope,
        "wall_clock_s": round(time.time() - t_start, 1), "contract_calibration": dict(Counter(cal)),
        "mutations_left_active_after_final_reset": leftover, "per_config": {}, "per_mutation": [],
    }

    def cls(r):
        m = mut_by_id.get(r["state"])
        if m is None:
            return "clean"
        exp = exposed(m, facts[r["journey_id"]])
        if m.behavior_preserving:
            return ("heldout_drift" if m.heldout else "drift") + ("_exposed" if exp else "_unexposed")
        return f"fault_{m.rca_label}" + ("_exposed" if exp else "_unexposed")

    for r in runs:
        r["class"] = cls(r)
    for cfg in args.configs:
        rs = [r for r in runs if r["config"] == cfg]
        by = defaultdict(list)
        for r in rs:
            by[r["class"]].append(r)
        passed = lambda xs: sum(x["status"] == "passed" for x in xs)  # noqa: E731
        fault_exp = [r for r in rs if r["class"].startswith("fault_") and r["class"].endswith("_exposed")]
        logic_exp = by["fault_logic_bug_exposed"]
        all_steps = [x for r in rs for x in r["step_latency_ms"]]
        clean_steps = [x for r in by["clean"] for x in r["step_latency_ms"]]

        from erp_qa.core.schemas import GroundingRecord
        recs = [GroundingRecord(**g) for r in rs for g in r["grounding"]]
        ui = [g for g in recs if g.purpose != "api_field"]
        summary["per_config"][cfg] = {
            "runs": len(rs),
            "clean_pass": _rate(passed(by["clean"]), len(by["clean"])),
            "drift_exposed_pass (heal success)": _rate(passed(by["drift_exposed"]), len(by["drift_exposed"])),
            "heldout_drift_exposed_pass": _rate(passed(by["heldout_drift_exposed"]), len(by["heldout_drift_exposed"])),
            "drift_unexposed_pass": _rate(passed(by["drift_unexposed"] + by["heldout_drift_unexposed"]),
                                          len(by["drift_unexposed"] + by["heldout_drift_unexposed"])),
            "fault_exposed_false_pass": _rate(passed(fault_exp), len(fault_exp)),
            "logic_bug_exposed_false_pass": _rate(passed(logic_exp), len(logic_exp)),
            "fault_exposed_status": dict(Counter(r["status"] for r in fault_exp)),
            "routing": {
                "decisions": len(recs),
                "by_tier": dict(Counter("unresolved" if g.tier is None else f"tier{g.tier}" for g in recs)),
                "by_method": dict(Counter(g.method for g in recs)),
                "tier2_status": dict(Counter(g.tier2 for g in recs)),
                "routed_below_threshold": sum(g.tier is None or g.tier == 2 for g in ui),
                "tier2_calls_executed": sum(g.tier2 in ("ok", "rejected", "error") for g in recs),
                "tier1_latency_ms_p50": pct([g.tier1_latency_ms for g in ui], 50),
                "tier1_latency_ms_p95": pct([g.tier1_latency_ms for g in ui], 95),
                "exact_latency_ms_p50": pct([g.latency_ms for g in ui if g.method == "exact"], 50),
                "semantic_latency_ms_p50": pct([g.latency_ms for g in ui if g.method.startswith("semantic")], 50),
                "semantic_latency_ms_p95": pct([g.latency_ms for g in ui if g.method.startswith("semantic")], 95),
                "tier2_latency_ms_p50": pct([g.tier2_latency_ms for g in recs if g.tier2_latency_ms], 50),
                "tier2_tokens_in": sum(g.tokens_in for g in recs), "tier2_tokens_out": sum(g.tokens_out for g in recs),
            },
            "step_latency_ms": {"all_p50": pct(all_steps, 50), "all_p95": pct(all_steps, 95),
                                "clean_p50": pct(clean_steps, 50), "clean_p95": pct(clean_steps, 95)},
            "journey_duration_ms_clean_p50": pct([r["duration_ms"] for r in by["clean"]], 50),
        }

    # paired comparison static vs each healing config on drift-exposed runs
    key = lambda r: (r["state"], r["journey_id"], r["repeat"])  # noqa: E731
    idx = {(r["config"],) + key(r): r for r in runs}
    summary["paired_vs_static"] = {}
    if "static" in args.configs:
        for cfg in [c for c in args.configs if c != "static"]:
            for scope in ("drift_exposed", "heldout_drift_exposed"):
                pairs = [(idx[("static",) + key(r)], r) for r in runs
                         if r["config"] == cfg and r["class"] == scope and ("static",) + key(r) in idx]
                b = sum(s["status"] != "passed" and h["status"] == "passed" for s, h in pairs)
                c = sum(s["status"] == "passed" and h["status"] != "passed" for s, h in pairs)
                summary["paired_vs_static"][f"{cfg}:{scope}"] = {
                    "pairs": len(pairs), "healed_only_by_cfg": b, "passed_only_by_static": c,
                    "mcnemar_exact_p": mcnemar_exact(b, c)}

    for m in muts:
        e = {"id": m.id, "rca_label": m.rca_label, "preserving": m.behavior_preserving, "heldout": m.heldout}
        for cfg in args.configs:
            rs = [r for r in runs if r["config"] == cfg and r["state"] == m.id]
            if not rs:
                continue
            exp = [r for r in rs if r["class"].endswith("_exposed")]
            e[cfg] = {"exposed": len(exp), "exposed_status": dict(Counter(r["status"] for r in exp)),
                      "unexposed_nonpass": sum(r["status"] != "passed" for r in rs if not r["class"].endswith("_exposed")),
                      "methods": dict(Counter(g["method"] for r in exp for g in r["grounding"]
                                              if g.get("method") not in ("exact",)))}
        summary["per_mutation"].append(e)

    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"{args.out}.json").write_text(json.dumps({"summary": summary, "runs": runs}, indent=1))
    (RESULTS / f"{args.out}.md").write_text(render_md(summary))
    print(json.dumps({c: {k: v for k, v in d.items() if k != "routing"} for c, d in summary["per_config"].items()},
                     indent=1))
    print(json.dumps(summary["paired_vs_static"], indent=1))
    return 0


def _fmt(r: dict) -> str:
    if not r or not r["n"]:
        return "n/a"
    lo, hi = r["wilson95"]
    return f"{100 * r['rate']:.1f}% ({r['k']}/{r['n']}; 95% CI {100 * lo:.1f}–{100 * hi:.1f})"


def render_md(s: dict) -> str:
    cfgs = s["configs"]
    md = ["# M3 evaluation: static vs DOM-only vs hybrid\n",
          f"Generated {s['generated_at']} at git `{s['git_rev']}` by `python -m benchmarks.run_m3_eval` "
          f"({s['journeys']} journeys; clean x{s['clean_repeats']}, each mutation x1; Tier-1 threshold "
          f"{s['threshold']}; hybrid scope: {s['hybrid_scope']}; wall clock {s['wall_clock_s']} s). "
          f"Contract calibration on clean suite: {s['contract_calibration']}.\n",
          "## Outcomes\n", "| Metric | " + " | ".join(cfgs) + " |", "|---|" + "---|" * len(cfgs)]
    for k in ["clean_pass", "drift_exposed_pass (heal success)", "heldout_drift_exposed_pass", "drift_unexposed_pass",
              "fault_exposed_false_pass", "logic_bug_exposed_false_pass"]:
        md.append(f"| {k} | " + " | ".join(_fmt(s["per_config"][c].get(k)) for c in cfgs) + " |")
    md.append("| fault_exposed_status | " + " | ".join(str(s["per_config"][c]["fault_exposed_status"] or "not run")
                                                     for c in cfgs) + " |")
    md += ["", "## Paired comparison vs static (exact McNemar)\n", "| Comparison | Pairs | Healed only by config | "
           "Passed only by static | p |", "|---|---|---|---|---|"]
    for k, v in s["paired_vs_static"].items():
        md.append(f"| {k} | {v['pairs']} | {v['healed_only_by_cfg']} | {v['passed_only_by_static']} | "
                  f"{v['mcnemar_exact_p']:.3g} |")
    md += ["", "## Routing and latency\n", "| Metric | " + " | ".join(cfgs) + " |", "|---|" + "---|" * len(cfgs)]
    keys = list(next(iter(s["per_config"].values()))["routing"].keys())
    for k in keys:
        md.append(f"| {k} | " + " | ".join(str(s["per_config"][c]["routing"].get(k)) for c in cfgs) + " |")
    for k in ["all_p50", "all_p95", "clean_p50", "clean_p95"]:
        md.append(f"| step_latency_ms {k} | " + " | ".join(str(s["per_config"][c]["step_latency_ms"][k])
                                                         for c in cfgs) + " |")
    md.append("| journey_duration_ms_clean_p50 | " + " | ".join(
        str(s["per_config"][c]["journey_duration_ms_clean_p50"]) for c in cfgs) + " |")
    md += ["", "## Per mutation (exposed runs)\n", "| Mutation | Label | Held-out | " + " | ".join(cfgs) + " |",
           "|---|---|---|" + "---|" * len(cfgs)]
    for e in s["per_mutation"]:
        cells = []
        for c in cfgs:
            d = e.get(c)
            cells.append("not run" if d is None else
                         f"{d['exposed_status']}" + (f" via {d['methods']}" if d["methods"] else "")
                         + (f"; unexposed non-pass {d['unexposed_nonpass']}" if d["unexposed_nonpass"] else ""))
        md.append(f"| `{e['id']}` | {e['rca_label']} | {'yes' if e['heldout'] else ''} | " + " | ".join(cells) + " |")
    md.append(f"\nMutations left active after final reset: {s['mutations_left_active_after_final_reset'] or 'none'}\n")
    return "\n".join(md) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
