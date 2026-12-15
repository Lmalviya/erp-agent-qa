"""M5: end-to-end benchmark suite, several seeds, three configurations.

    python -m mock_erp up --detach
    python -m benchmarks.run_eval                       # 3 seeds, ~3.5 h on 4 CPU cores with a local Tier-2 VLM
    python -m benchmarks.run_eval --seeds 0 --only ui.customer_select_relabelled   # quick smoke
    python -m benchmarks.report                         # tables from benchmarks/results/m5_eval.json

Configurations (``erp_qa.execution.runner``):

* ``static``      - literal selectors / JSON paths (the M2 baseline);
* ``dom_only``    - Tier-1 DOM/accessibility grounder + API contract healing;
* ``hybrid_rca``  - Tier 1 + Tier-2 VLM fallback below the threshold, and the
  deterministic RCA agent on every non-passing run (plus the RCA ablation and
  the deterministic RCA baselines on the same runs).

Tier-2 backend: ``--tier2 ollama`` (default; local open-weights VLM, CPU) or
``--tier2 claude`` (needs Anthropic credentials). If the backend is not
available the hybrid still runs and every routed decision is logged as
``unavailable``: nothing is simulated.

What a *seed* changes: the order of configurations and of (state, journey)
runs within a configuration (``random.Random(seed)``), and the random
baseline of the impact evaluation. The system under test is deterministic
(every run starts from a reset sandbox), so differences between seeds measure
order dependence and timing flakiness; they are reported, not averaged away.

Every run is appended to ``benchmarks/results/<out>.partial.jsonl`` as it
finishes; a rerun with the same arguments resumes from it.
"""
from __future__ import annotations

import argparse
import json
import platform
import random
import time
from collections import Counter
from pathlib import Path

from benchmarks.harness import SandboxControl, exposed, journey_facts, mutations
from benchmarks.run_baseline import _git_rev
from benchmarks.run_impact_eval import evaluate as impact_evaluate
from benchmarks.run_rca_eval import _row
from erp_qa.core.sandbox import Sandbox
from erp_qa.execution.runner import grounding_records, make_executor
from erp_qa.grounding.tier2 import ClaudeTier2, OllamaTier2
from erp_qa.journeys.loader import load_journeys
from erp_qa.rca.baselines import BASELINES
from erp_qa.rca.evidence import invalid_evidence
from erp_qa.rca.rca_agent import RCAAgent, RCAContext
from erp_qa.rca.refdata import ReferenceDataProbe
from erp_qa.telemetry.otel_client import OtelClient

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "benchmarks" / "results"
CONFIGS = ("static", "dom_only", "hybrid_rca")
EXECUTOR = {"static": "static", "dom_only": "dom_only", "hybrid_rca": "hybrid"}


def _grounding(res) -> list[dict]:
    keep = ("purpose", "tier", "method", "healed", "tier2", "latency_ms", "tier1_latency_ms", "tier2_latency_ms",
            "tokens_in", "tokens_out", "candidates", "chosen", "selector")
    return [{k: v for k, v in g.model_dump().items() if k in keep} for g in grounding_records(res)]


def _rca(res, journey, m, oc: OtelClient, probe: ReferenceDataProbe, agent: RCAAgent) -> dict:
    t0 = time.perf_counter()
    idx = oc.index(res.run_id)
    t_idx = (time.perf_counter() - t0) * 1e3
    t0 = time.perf_counter()
    diffs = probe.diffs()
    t_probe = (time.perf_counter() - t0) * 1e3
    root, label = (m.root_service, m.rca_label) if m else ("none", "none")
    out = {"index_ms": round(t_idx, 2), "probe_ms": round(t_probe, 2), "n_spans": len(idx.spans),
           "n_logs": len(idx.logs), "methods": {}}
    t0 = time.perf_counter()
    v, ctx = agent.analyse(res, idx, journey, diffs=diffs)
    out["agent_ms"] = round((time.perf_counter() - t0) * 1e3, 3)
    out["methods"]["agent"] = _row(v, invalid_evidence(v, ctx), root, label)
    out["summary"] = v.summary[:500]
    v, ctx = agent.analyse(res, idx, journey, diffs=[])
    out["methods"]["agent_no_probe"] = _row(v, invalid_evidence(v, ctx), root, label)
    ctx0 = RCAContext(index=idx, result=res, diffs=diffs)
    for name, fn in BASELINES.items():
        v = fn(res, idx, journey)
        out["methods"][f"baseline:{name}"] = _row(v, invalid_evidence(v, ctx0), root, label)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest")
    ap.add_argument("--journeys", default=str(REPO / "journeys" / "golden"))
    ap.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    ap.add_argument("--configs", nargs="+", default=list(CONFIGS), choices=CONFIGS)
    ap.add_argument("--tier2", choices=["ollama", "claude"], default="ollama")
    ap.add_argument("--tier2-model", help="override the Tier-2 model id")
    ap.add_argument("--threshold", type=float, default=0.5)
    ap.add_argument("--only", nargs="*", help="restrict to these mutation ids (clean state is always run)")
    ap.add_argument("--no-impact", action="store_true")
    ap.add_argument("--out", default="m5_eval")
    args = ap.parse_args(argv)

    sb = Sandbox.load(args.manifest)
    ctl = SandboxControl(sb)
    journeys = load_journeys(args.journeys)
    jby = {j.journey_id: j for j in journeys}
    facts = {j.journey_id: journey_facts(j) for j in journeys}
    muts = [m for m in mutations() if not args.only or m.id in args.only]
    mby = {m.id: m for m in muts}
    states = ["clean"] + [m.id for m in muts]
    tier2 = (OllamaTier2(args.tier2_model) if args.tier2 == "ollama" else ClaudeTier2(args.tier2_model))
    t2_ok, t2_why = tier2.available()
    print(f"tier 2 backend {tier2.name} ({tier2.model}): {'available' if t2_ok else 'UNAVAILABLE - ' + t2_why}",
          flush=True)

    RESULTS.mkdir(parents=True, exist_ok=True)
    part = RESULTS / f"{args.out}.partial.jsonl"
    done: dict[tuple, dict] = {}
    impact: dict[int, dict] = {}
    if part.exists():
        for line in part.read_text().splitlines():
            r = json.loads(line)
            if r["type"] == "run":
                done[(r["seed"], r["config"], r["state"], r["journey_id"])] = r
            elif r["type"] == "impact":
                impact[r["seed"]] = r
        print(f"resuming: {len(done)} runs, impact seeds {sorted(impact)} already recorded", flush=True)

    def emit(rec: dict) -> None:
        with part.open("a") as f:
            f.write(json.dumps(rec) + "\n")

    # Contract calibration (clean only, results not counted), shared by every seed.
    contracts = REPO / "var" / f"{args.out}_contracts.json"
    if not contracts.exists():
        with make_executor(sb, "dom_only", contracts_path=contracts, threshold=args.threshold) as ex:
            ex.contracts.learning = True
            cal = Counter(ex.run(j).status.value for j in journeys)
            ex.contracts.learning = False
            ex.contracts.save()
        print(f"contract calibration on the clean suite: {dict(cal)}", flush=True)

    oc, probe, agent = OtelClient(sb), ReferenceDataProbe(sb), RCAAgent()
    t_start = time.time()
    for seed in args.seeds:
        rng = random.Random(seed)
        if not args.no_impact and seed not in impact:
            ctl.reset()
            out = impact_evaluate(sb, args.journeys, seeds=1000, rng_seed=seed)
            rec = {"type": "impact", "seed": seed, "aggregate": out["summary"]["aggregate"],
                   "clean_coverage_runs": out["summary"]["clean_coverage_runs"],
                   "per_mutation": [{"id": e["id"], "heldout": e["heldout"], "relevant": e["relevant"],
                                     "methods": {n: {k: v for k, v in d.items() if k != "missed"}
                                                 for n, d in e["methods"].items()}} for e in out["per_mutation"]]}
            emit(rec)
            impact[seed] = rec
            print(f"seed {seed} impact: recall@5 {rec['aggregate']['impact']['recall@5']}", flush=True)
        cfgs = list(args.configs)
        rng.shuffle(cfgs)
        for cfg in cfgs:
            jobs = [(s, j.journey_id) for s in states for j in journeys]
            rng.shuffle(jobs)
            todo = [x for x in jobs if (seed, cfg, *x) not in done]
            if not todo:
                continue
            t_cfg = time.time()
            kw = {"tier2": tier2} if cfg == "hybrid_rca" else {}
            with make_executor(sb, EXECUTOR[cfg], contracts_path=contracts, threshold=args.threshold, **kw) as ex:
                for i, (state, jid) in enumerate(todo, 1):
                    m = mby.get(state)
                    ctl.reset()
                    if m:
                        ctl.apply(m.id)
                    res = ex.run(jby[jid], reset=False)
                    err = next((s.error for s in res.steps if s.error), None)
                    rec = {"type": "run", "seed": seed, "config": cfg, "state": state, "journey_id": jid,
                           "exposed": exposed(m, facts[jid]) if m else None,
                           "status": res.status.value, "run_id": res.run_id, "duration_ms": res.duration_ms,
                           "first_error": err[:200] if err else None,
                           "failed_assertions": [a.assertion_id for a in res.failed_assertions],
                           "step_latency_ms": [s.latency_ms for s in res.steps if s.status.value != "skipped"],
                           "grounding": _grounding(res)}
                    if cfg == "hybrid_rca" and res.status.value != "passed":
                        rec["rca"] = _rca(res, jby[jid], m, oc, probe, agent)
                    emit(rec)
                    done[(seed, cfg, state, jid)] = rec
                    if i % 100 == 0:
                        print(f"  seed {seed} {cfg:<10} {i}/{len(todo)}", flush=True)
            st = Counter(r["status"] for k, r in done.items() if k[0] == seed and k[1] == cfg)
            print(f"seed {seed} {cfg:<10} done in {time.time() - t_cfg:.0f} s: {dict(st)}", flush=True)
    ctl.reset()
    leftover = {k: v for k, v in ctl.active().items() if v}

    meta = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "git_rev": _git_rev(),
            "python": platform.python_version(), "machine": platform.machine(), "seeds": args.seeds,
            "configs": args.configs, "journeys": len(journeys), "states": states, "threshold": args.threshold,
            "tier2": {"backend": tier2.name, "model": tier2.model, "available": t2_ok, "reason": t2_why},
            "wall_clock_s_this_invocation": round(time.time() - t_start, 1),
            "mutations_left_active_after_final_reset": leftover}
    runs = [r for r in done.values() if r["seed"] in args.seeds and r["config"] in args.configs
            and r["state"] in states]
    (RESULTS / f"{args.out}.json").write_text(json.dumps(
        {"meta": meta, "impact": [impact[s] for s in args.seeds if s in impact], "runs": runs}, indent=0))
    print(f"wrote {RESULTS / (args.out + '.json')} ({len(runs)} runs); now: python -m benchmarks.report --in {args.out}")
    from benchmarks.report import main as report_main
    return report_main(["--in", args.out])


if __name__ == "__main__":
    raise SystemExit(main())
