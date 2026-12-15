"""M2: run the deterministic static baseline over the golden suite on the clean
ERP and under every fault injector, and write measured results.

    python -m mock_erp up --detach
    python -m benchmarks.run_baseline [--clean-repeats 3] [--mutation-repeats 2]

Outputs (all numbers come from this run, nothing is hand-entered):
    benchmarks/results/m2_static_baseline.json   per-run status matrix + summary
    benchmarks/results/m2_static_baseline.md     tables for the M2 report / README
"""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import time
from collections import Counter, defaultdict
from pathlib import Path

from benchmarks.harness import SandboxControl, exposed, journey_facts, mutations
from erp_qa.core.sandbox import Sandbox
from erp_qa.execution.journey_executor import JourneyExecutor
from erp_qa.journeys.loader import load_journeys

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "benchmarks" / "results"


def _git_rev() -> str:
    try:
        rev = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, text=True).strip()
        # Only code/data changes make a result irreproducible; doc edits during a run do not.
        dirty = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no", "--", ".",
                                         ":!docs", ":!*.md", ":!benchmarks/results"], cwd=REPO, text=True)
        return rev + ("-dirty" if dirty.strip() else "")
    except Exception:
        return "unknown"


def _pct(n: int, d: int) -> str:
    return "n/a" if d == 0 else f"{100 * n / d:.1f}% ({n}/{d})"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--journeys", default=str(REPO / "journeys" / "golden"))
    ap.add_argument("--clean-repeats", type=int, default=3)
    ap.add_argument("--mutation-repeats", type=int, default=2)
    ap.add_argument("--only", nargs="*", help="subset of mutation ids")
    args = ap.parse_args(argv)

    sb = Sandbox.load(args.manifest)
    ctl = SandboxControl(sb)
    journeys = load_journeys(args.journeys)
    facts = {j.journey_id: journey_facts(j) for j in journeys}
    muts = [m for m in mutations() if not args.only or m.id in args.only]
    runs: list[dict] = []
    t_start = time.time()

    def run_all(state: str, repeats: int, mutation_id: str | None) -> None:
        for rep in range(repeats):
            for j in journeys:
                ctl.reset()
                if mutation_id:
                    ctl.apply(mutation_id)
                res = ex.run(j, reset=False)
                err = next((s.error for s in res.steps if s.error), None)
                runs.append({
                    "state": state, "repeat": rep, "journey_id": j.journey_id, "status": res.status.value,
                    "run_id": res.run_id, "duration_ms": res.duration_ms,
                    "first_error": err[:160] if err else None,
                    "failed_assertions": [a.assertion_id for a in res.failed_assertions],
                    "inconclusive_assertions": [a.assertion_id for a in res.failed_assertions if a.inconclusive],
                })
            print(f"  {state:<40} repeat {rep}: "
                  f"{dict(Counter(r['status'] for r in runs if r['state'] == state and r['repeat'] == rep))}", flush=True)

    with JourneyExecutor(sb) as ex:
        run_all("clean", args.clean_repeats, None)
        for m in muts:
            run_all(m.id, args.mutation_repeats, m.id)
    ctl.reset()
    leftover = {k: v for k, v in ctl.active().items() if v}

    # ------------------------------------------------------------------ summarise
    by_state: dict[str, list[dict]] = defaultdict(list)
    for r in runs:
        by_state[r["state"]].append(r)

    def deterministic(state: str) -> bool:
        per_j = defaultdict(set)
        for r in by_state[state]:
            per_j[r["journey_id"]].add((r["status"], tuple(r["failed_assertions"])))
        return all(len(v) == 1 for v in per_j.values())

    clean = by_state["clean"]
    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "git_rev": _git_rev(),
        "python": platform.python_version(),
        "journeys": len(journeys),
        "clean_repeats": args.clean_repeats,
        "mutation_repeats": args.mutation_repeats,
        "wall_clock_s": round(time.time() - t_start, 1),
        "mutations_left_active_after_final_reset": leftover,
        "clean": {"runs": len(clean), "passed": sum(r["status"] == "passed" for r in clean),
                  "deterministic_across_repeats": deterministic("clean")},
        "mutations": [],
    }
    agg = defaultdict(lambda: Counter())
    for m in muts:
        rows = by_state[m.id]
        exp = [r for r in rows if exposed(m, facts[r["journey_id"]])]
        unexp = [r for r in rows if not exposed(m, facts[r["journey_id"]])]
        entry = {
            "id": m.id, "group": m.group, "rca_label": m.rca_label, "root_service": m.root_service,
            "behavior_preserving": m.behavior_preserving,
            "exposed_runs": len(exp), "unexposed_runs": len(unexp),
            "exposed_status": dict(Counter(r["status"] for r in exp)),
            "unexposed_status": dict(Counter(r["status"] for r in unexp)),
            "deterministic_across_repeats": deterministic(m.id),
        }
        n_exp_pass = sum(r["status"] == "passed" for r in exp)
        n_unexp_nonpass = sum(r["status"] != "passed" for r in unexp)
        if m.behavior_preserving:
            entry["exposed_break_rate"] = _pct(len(exp) - n_exp_pass, len(exp))
            agg["drift"].update(exposed=len(exp), broken=len(exp) - n_exp_pass,
                                error=sum(r["status"] == "error" for r in exp),
                                failed=sum(r["status"] == "failed" for r in exp))
        else:
            entry["detection_rate"] = _pct(len(exp) - n_exp_pass, len(exp))
            entry["false_pass_rate"] = _pct(n_exp_pass, len(exp))
            agg["fault"].update(exposed=len(exp), false_pass=n_exp_pass,
                                failed=sum(r["status"] == "failed" for r in exp),
                                error=sum(r["status"] == "error" for r in exp))
        entry["collateral_nonpass_on_unexposed"] = _pct(n_unexp_nonpass, len(unexp))
        summary["mutations"].append(entry)
    summary["aggregate"] = {
        "clean_pass_rate": _pct(summary["clean"]["passed"], summary["clean"]["runs"]),
        "drift_exposed_break_rate": _pct(agg["drift"]["broken"], agg["drift"]["exposed"]),
        "drift_exposed_breaks_as_error": agg["drift"]["error"],
        "drift_exposed_breaks_as_failed": agg["drift"]["failed"],
        "fault_exposed_false_pass_rate": _pct(agg["fault"]["false_pass"], agg["fault"]["exposed"]),
        "fault_exposed_detected_as_failed": agg["fault"]["failed"],
        "fault_exposed_detected_as_error": agg["fault"]["error"],
    }

    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "m2_static_baseline.json").write_text(json.dumps({"summary": summary, "runs": runs}, indent=1))
    md = [f"# M2 static baseline results\n",
          f"Generated {summary['generated_at']} at git `{summary['git_rev']}` by `python -m benchmarks.run_baseline` "
          f"({summary['journeys']} journeys; clean x{args.clean_repeats}, each mutation x{args.mutation_repeats}; "
          f"wall clock {summary['wall_clock_s']} s).\n",
          "## Aggregate\n", "| Metric | Value |", "|---|---|"]
    md += [f"| {k} | {v} |" for k, v in summary["aggregate"].items()]
    md += [f"| clean deterministic across repeats | {summary['clean']['deterministic_across_repeats']} |",
           f"| mutations left active after final reset | {leftover or 'none'} |", "",
           "## Per mutation\n",
           "| Mutation | Group | Preserving | Exposed runs | Exposed status | Break / detection rate | False-pass | "
           "Collateral non-pass (unexposed) | Deterministic |",
           "|---|---|---|---|---|---|---|---|---|"]
    for e in summary["mutations"]:
        rate = e.get("exposed_break_rate") or e.get("detection_rate")
        md.append(f"| `{e['id']}` | {e['group']} | {e['behavior_preserving']} | {e['exposed_runs']} | "
                  f"{e['exposed_status']} | {rate} | {e.get('false_pass_rate', '—')} | "
                  f"{e['collateral_nonpass_on_unexposed']} | {e['deterministic_across_repeats']} |")
    (RESULTS / "m2_static_baseline.md").write_text("\n".join(md) + "\n")
    print(json.dumps(summary["aggregate"], indent=2))
    print(f"wrote {RESULTS / 'm2_static_baseline.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
