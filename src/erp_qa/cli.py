"""erp-qa command line.

    erp-qa validate journeys/golden
    erp-qa run journeys/golden/o2c_happy_001.yaml --repeat 5
    erp-qa trace-check <run_id> [--tree]
    erp-qa gate m1          # Milestone-1 exit-criteria check, writes var/reports/m1_gate.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

from erp_qa.core.sandbox import Sandbox
from erp_qa.core.schemas import Verdict
from erp_qa.execution.journey_executor import JourneyExecutor
from erp_qa.journeys.loader import load_journey, load_journeys
from erp_qa.telemetry.collector_client import CollectorClient
from erp_qa.telemetry.trace_check import check_run_trace, render_tree

REPO = Path(__file__).resolve().parents[2]
HAPPY_PATH = REPO / "journeys" / "golden" / "o2c_happy_001.yaml"


def _print_run(res) -> None:
    print(f"{res.run_id}  {res.journey_id}  {res.status.value.upper():7}  {res.duration_ms:8.1f} ms  trace={res.trace_id}")
    for s in res.steps:
        mark = {"passed": "ok", "failed": "FAIL", "error": "ERR", "skipped": "skip"}[s.status.value]
        print(f"    [{mark:4}] {s.step_id:<20} {s.latency_ms:7.1f} ms {s.error or ''}")
        for g in s.grounding:
            if g.method != "exact":
                print(f"           ground {g.purpose:9} {g.method:<15} tier={g.tier} conf={g.confidence} "
                      f"-> {g.chosen} (tier2={g.tier2}, {g.latency_ms:.0f} ms)")
    for a in res.failed_assertions:
        print(f"    assertion {a.assertion_id} FAILED: expected={a.expected!r} actual={a.actual!r} {a.message}")


def cmd_validate(args) -> int:
    path = Path(args.path)
    journeys = load_journeys(path) if path.is_dir() else [load_journey(path)]
    for j in journeys:
        n_assert = sum(len(s.assertions) for s in j.steps) + len(j.final_assertions)
        print(f"  valid  {j.journey_id:<24} steps={len(j.steps)} assertions={n_assert}")
    return 0


def cmd_run(args) -> int:
    sb = Sandbox.load(args.manifest)
    journey = load_journey(args.journey)
    from erp_qa.execution.runner import make_executor
    ex = make_executor(sb, args.config, contracts_path=Path(args.contracts) if args.contracts else None,
                       threshold=args.threshold, headless=not args.headed)
    if args.learn_contracts:
        if ex.contracts is None:
            raise SystemExit("--learn-contracts needs --config dom_only|hybrid")
        ex.contracts.learning = True
    results = []
    for _ in range(args.repeat):
        res = ex.run(journey, reset=not args.no_reset)
        _print_run(res)
        results.append(res)
        if args.rca and res.status != Verdict.PASSED:
            _print_rca(sb, res, journey)
    if args.learn_contracts:
        ex.contracts.save()
    if args.json_out:
        Path(args.json_out).write_text(json.dumps([r.model_dump(mode="json") for r in results], indent=2))
    return 0 if all(r.status == Verdict.PASSED for r in results) else 1


def _print_rca(sb: Sandbox, res, journey) -> None:
    """Explain a non-passing run (M4). Runs before any reset, so the probe sees the faulty state."""
    from erp_qa.rca.evidence import invalid_evidence
    from erp_qa.rca.rca_agent import RCAAgent
    from erp_qa.rca.refdata import ReferenceDataProbe
    from erp_qa.telemetry.otel_client import OtelClient
    v, ctx = RCAAgent(ReferenceDataProbe(sb)).analyse(res, OtelClient(sb).index(res.run_id), journey)
    print(f"  RCA  {v.fault_category} in {v.suspected_service}  (ranked {v.ranked_services}, confidence {v.confidence})")
    print(f"       {v.summary}")
    for e in v.evidence:
        print(f"       [{e.kind}] {e.ref}  {e.quote[:110]}")
    bad = invalid_evidence(v, ctx)
    print(f"       evidence check: {'all pointers resolve' if not bad else bad}")


def cmd_trace_check(args) -> int:
    sb = Sandbox.load(args.manifest)
    client = CollectorClient(sb.collector_url)
    res = check_run_trace(client, args.run_id)
    print(res.model_dump_json(indent=2))
    if args.tree and res.trace_ids:
        print(render_tree(client.trace(res.trace_ids[0])))
    return 0 if res.passed else 1


def cmd_gate_m1(args) -> int:
    """Exit criteria: 5 consecutive deterministic passes w/ reset + connected trace each run."""
    sb = Sandbox.load(args.manifest)
    client = CollectorClient(sb.collector_url)
    journey = load_journey(HAPPY_PATH)
    ex = JourneyExecutor(sb)
    runs = []
    for i in range(args.runs):
        res = ex.run(journey, reset=True)
        tc = check_run_trace(client, res.run_id)
        _print_run(res)
        print(f"    trace: passed={tc.passed} spans={tc.span_count} services={tc.services} edges={tc.edges}")
        runs.append({"run": res.model_dump(mode="json"), "trace_check": tc.model_dump(mode="json")})
    # Determinism: identical captured variables and identical assertion actuals across runs.
    fingerprints = {
        json.dumps({"vars": r["run"]["variables"],
                    "actuals": [(a["assertion_id"], a["actual"]) for a in r["run"]["final_assertions"]]},
                   sort_keys=True, default=str)
        for r in runs
    }
    durations = [r["run"]["duration_ms"] for r in runs]
    resets = [r["run"]["reset_ms"] for r in runs]
    summary = {
        "gate": "M1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "journey_id": journey.journey_id,
        "runs": len(runs),
        "runs_passed": sum(r["run"]["status"] == "passed" for r in runs),
        "traces_connected": sum(r["trace_check"]["passed"] for r in runs),
        "identical_state_fingerprint_across_runs": len(fingerprints) == 1,
        "journey_duration_ms": {"median": statistics.median(durations), "min": min(durations), "max": max(durations)},
        "reset_ms": {"median": statistics.median(resets), "max": max(resets)},
        "spans_per_run": [r["trace_check"]["span_count"] for r in runs],
    }
    summary["passed"] = (summary["runs_passed"] == len(runs) and summary["traces_connected"] == len(runs)
                         and summary["identical_state_fingerprint_across_runs"])
    out = REPO / "var" / "reports" / "m1_gate.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "runs": runs}, indent=2, default=str))
    print(json.dumps(summary, indent=2))
    print(f"report: {out}")
    if args.tree:
        print(render_tree(client.trace(runs[-1]["trace_check"]["trace_ids"][0])))
    return 0 if summary["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="erp-qa")
    ap.add_argument("--manifest", default=None, help="sandbox manifest (default var/sandbox.json)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate"); p.add_argument("path"); p.set_defaults(fn=cmd_validate)
    p = sub.add_parser("run"); p.add_argument("journey"); p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--no-reset", action="store_true"); p.add_argument("--headed", action="store_true")
    p.add_argument("--json-out")
    p.add_argument("--config", choices=["static", "dom_only", "hybrid"], default="static",
                   help="static = literal selectors (M2 baseline); dom_only = Tier-1 grounder; hybrid = + Tier-2 VLM")
    p.add_argument("--threshold", type=float, default=0.5, help="Tier-1 confidence below which Tier 2 is used")
    p.add_argument("--contracts", help="API contract store (JSON) for schema-drift healing")
    p.add_argument("--learn-contracts", action="store_true", help="record API contracts from this (clean) run")
    p.add_argument("--rca", action="store_true", help="explain non-passing runs with the M4 RCA agent")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("trace-check"); p.add_argument("run_id"); p.add_argument("--tree", action="store_true")
    p.set_defaults(fn=cmd_trace_check)
    p = sub.add_parser("gate"); p.add_argument("milestone", choices=["m1"]); p.add_argument("--runs", type=int, default=5)
    p.add_argument("--tree", action="store_true"); p.set_defaults(fn=cmd_gate_m1)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
