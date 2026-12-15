"""M3: impact analysis vs random and keyword selection.

    python -m mock_erp up --detach
    python -m benchmarks.run_impact_eval

1. Runs the golden suite once on the clean system (static executor) and reads
   each run's SERVER spans from the collector -> runtime coverage.
2. Builds a change manifest per mutation from source (``change_manifests``).
3. Ranks journeys with the impact agent (with and without OCEL process
   propagation), the keyword baseline and a random baseline (1000 seeds).
4. Scores against ground truth ``harness.exposed``.

Recall@K/Precision@K use the exact expectation under random tie-breaking, so
a method gets no credit for an arbitrary order among equal scores.
Outputs: benchmarks/results/m3_impact.{json,md}
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import yaml

from benchmarks.change_manifests import manifest_for
from benchmarks.datasets.ocel import load_ocel_json
from benchmarks.harness import exposed, journey_facts, mutations
from benchmarks.run_baseline import _git_rev
from erp_qa.core.sandbox import Sandbox
from erp_qa.execution.journey_executor import JourneyExecutor
from erp_qa.impact.coverage import RowIndex, build_coverage
from erp_qa.impact.impact_agent import (ImpactAgent, expected_precision_at_k, expected_recall_at_k,
                                        keyword_scores, random_recall_at_k)
from erp_qa.impact.process_graph import ProcessGraph
from erp_qa.impact.static_map import analyse, default_modules
from erp_qa.journeys.loader import load_journeys
from erp_qa.telemetry.collector_client import CollectorClient

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "benchmarks" / "results"
OCEL = REPO / "data" / "external" / "ocel" / "order_management.json"
KS = (5, 10)


def _mean(xs):
    xs = [x for x in xs if x == x]
    return round(sum(xs) / len(xs), 4) if xs else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--journeys", default=str(REPO / "journeys" / "golden"))
    ap.add_argument("--seeds", type=int, default=1000)
    args = ap.parse_args(argv)
    out = evaluate(Sandbox.load(args.manifest), args.journeys, seeds=args.seeds)
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "m3_impact.json").write_text(json.dumps(out, indent=1))
    (RESULTS / "m3_impact.md").write_text(render_md(out))
    print(json.dumps(out["summary"]["aggregate"], indent=1))
    return 0


def evaluate(sb: Sandbox, journeys_dir: str, *, seeds: int = 1000, rng_seed: int = 0) -> dict:
    """Coverage from one clean run, then score every change manifest (used by M3 and the M5 suite)."""
    t0 = time.time()
    journeys = load_journeys(journeys_dir)
    facts = {j.journey_id: journey_facts(j) for j in journeys}
    texts = {yaml.safe_load(p.read_text())["journey_id"]: p.read_text()
             for p in sorted(Path(journeys_dir).glob("*.yaml"))}

    # ---- 1. runtime coverage from a clean run
    cc = CollectorClient(sb.collector_url)
    rows = RowIndex(sb)
    coverage, clean_status = {}, {}
    with JourneyExecutor(sb) as ex:
        for j in journeys:
            res = ex.run(j)
            clean_status[j.journey_id] = res.status.value
            spans = cc.spans_for_run(res.run_id)
            coverage[j.journey_id] = build_coverage(j, spans, rows, texts.get(j.journey_id, ""))

    maps = analyse(default_modules(REPO))
    process = ProcessGraph(load_ocel_json(OCEL).object_centric_dfg()) if OCEL.exists() else None
    agents = {"impact": ImpactAgent(coverage, maps, process), "impact_no_process": ImpactAgent(coverage, maps, None)}

    # ---- 2-4. per mutation
    n = len(journeys)
    per_mut, agg = [], {}
    for m in mutations():
        man = manifest_for(m)
        rel = {jid for jid, f in facts.items() if exposed(m, f)}
        methods = {name: {i.journey_id: i.score for i in a.rank(man)} for name, a in agents.items()}
        methods["keyword"] = keyword_scores(man, coverage)
        entry = {"id": m.id, "rca_label": m.rca_label, "heldout": m.heldout, "relevant": len(rel), "methods": {}}
        for name, scores in methods.items():
            sel = {j for j, s in scores.items() if s > 0}
            d = {f"recall@{k}": round(expected_recall_at_k(scores, rel, k), 4) for k in KS}
            d |= {f"precision@{k}": round(expected_precision_at_k(scores, rel, k), 4) for k in KS}
            d |= {"selected": len(sel), "selection_recall": round(len(sel & rel) / len(rel), 4) if rel else None,
                  "selection_precision": round(len(sel & rel) / len(sel), 4) if sel else None,
                  "skipped_ratio": round(1 - len(sel) / n, 4), "missed": sorted(rel - sel)}
            entry["methods"][name] = d
        # random: Recall@K by simulation; selection of the same size as the impact agent
        rnd = {f"recall@{k}": round(random_recall_at_k(n, len(rel), k, seeds=seeds, rng_seed=rng_seed)[0], 4) for k in KS}
        rnd |= {f"precision@{k}": round(rnd[f"recall@{k}"] * len(rel) / k, 4) for k in KS}
        m_sel = entry["methods"]["impact"]["selected"]
        rnd |= {"selected": m_sel, "selection_recall": round(m_sel / n, 4), "skipped_ratio": round(1 - m_sel / n, 4),
                "note": "random subset of the impact agent's selection size: expected recall = size/N"}
        entry["methods"]["random"] = rnd
        entry["top_reasons"] = [{"journey": i.journey_id, "score": i.score, "why": i.reasons[:3]}
                                for i in agents["impact"].rank(man)[:3]]
        per_mut.append(entry)

    names = ["impact", "impact_no_process", "keyword", "random"]
    for name in names:
        ms = [e["methods"][name] for e in per_mut]
        agg[name] = {k: _mean([x[k] for x in ms]) for k in
                     [f"recall@{k}" for k in KS] + [f"precision@{k}" for k in KS] + ["selection_recall", "skipped_ratio"]}
        agg[name]["missed_relevant_total"] = sum(len(x.get("missed", [])) for x in ms) if name != "random" else None
        agg[name]["mutations_with_full_selection_recall"] = sum(x["selection_recall"] == 1.0 for x in ms)

    out = {"summary": {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "git_rev": _git_rev(),
                       "journeys": n, "mutations": len(per_mut), "seeds": seeds, "rng_seed": rng_seed,
                       "clean_coverage_runs": clean_status, "process_graph": bool(process),
                       "wall_clock_s": round(time.time() - t0, 1), "aggregate": agg},
           "per_mutation": per_mut,
           "coverage": {j: {"routes": sorted(c.routes), "row_keys": sorted(c.row_keys),
                            "selector_ids": sorted(c.selector_ids)} for j, c in coverage.items()}}
    return out


def render_md(out: dict) -> str:
    s = out["summary"]
    names = ["impact", "impact_no_process", "keyword", "random"]
    md = ["# M3 impact analysis: Recall@K and skipped-test ratio\n",
          f"Generated {s['generated_at']} at git `{s['git_rev']}` by `python -m benchmarks.run_impact_eval` "
          f"({s['journeys']} journeys, {s['mutations']} change manifests; random = {s['seeds']} seeds; "
          f"Recall/Precision@K are exact expectations under random tie-breaking). Clean coverage runs: "
          f"{sorted(set(s['clean_coverage_runs'].values()))}.\n",
          "## Mean over change manifests\n",
          "| Metric | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for k in next(iter(s["aggregate"].values())):
        md.append(f"| {k} | " + " | ".join(str(s["aggregate"][n][k]) for n in names) + " |")
    md += ["", "Selection = every journey with a non-zero score (the subset a CI job would run). "
           "`skipped_ratio` = 1 - selected/N; `selection_recall` = exposed journeys selected / exposed journeys.\n",
           "## Per change\n", "| Change | Relevant | impact R@5 / R@10 / sel. recall / skipped | "
           "keyword R@5 / R@10 / sel. recall / skipped | random R@5 / R@10 |", "|---|---|---|---|---|"]
    for e in out["per_mutation"]:
        i, k, r = e["methods"]["impact"], e["methods"]["keyword"], e["methods"]["random"]
        md.append(f"| `{e['id']}`{' (held-out)' if e['heldout'] else ''} | {e['relevant']} | "
                  f"{i['recall@5']} / {i['recall@10']} / {i['selection_recall']} / {i['skipped_ratio']} | "
                  f"{k['recall@5']} / {k['recall@10']} / {k['selection_recall']} / {k['skipped_ratio']} | "
                  f"{r['recall@5']} / {r['recall@10']} |")
    return "\n".join(md) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
