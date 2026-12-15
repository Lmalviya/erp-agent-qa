"""M4 evaluation on the mock ERP: root-cause localisation + fault classification.

For every catalogued fault and every golden journey: reset, inject, run the
journey with the M3 ``dom_only`` executor and, if the run did not pass, hand
the run (result + spans + logs + master-data probe) to

* the RCA agent (``agent``) and the agent without the master-data probe
  (``agent_no_probe``, ablation);
* the naive deterministic baselines (first error span, most error logs, first
  failed assertion's owner);
* the naive raw-log LLM baseline, only if Anthropic credentials exist (else it
  is reported as *not run*).

Ground truth (``root_service``, ``rca_label``) comes from the fault registry
via ``benchmarks.harness``; no RCA component sees it. Every verdict's evidence
pointers are resolved against the run (``erp_qa.rca.evidence``).

Development split: the agent's rules were written while looking at the first
two exposed journeys per fault (``scratchpad smoke set``); those runs are
tagged ``dev`` and every metric is also reported on the remaining ``heldout``
runs.

    python -m benchmarks.run_rca_eval            # ~15-20 min, stack must be up
"""
from __future__ import annotations

import argparse
import json
import platform
import time
from collections import Counter, defaultdict
from pathlib import Path

from benchmarks.harness import SandboxControl, exposed, journey_facts, mutations
from benchmarks.run_baseline import _git_rev
from benchmarks.run_m3_eval import mcnemar_exact, pct, wilson
from erp_qa.core.sandbox import Sandbox
from erp_qa.execution.runner import make_executor
from erp_qa.journeys.loader import load_journeys
from erp_qa.rca.baselines import BASELINES
from erp_qa.rca.evidence import invalid_evidence
from erp_qa.rca.llm import RawLogLLMBaseline
from erp_qa.rca.rca_agent import RCAAgent, RCAContext
from erp_qa.rca.refdata import ReferenceDataProbe
from erp_qa.telemetry.otel_client import OtelClient

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "benchmarks" / "results"
METHODS = ["agent", "agent_no_probe", *[f"baseline:{b}" for b in BASELINES], "baseline:raw_log_llm"]


def _row(v, bad: list[str], root: str, label: str) -> dict:
    return {
        "service": v.suspected_service, "category": v.fault_category, "ranked": v.ranked_services,
        "confidence": v.confidence, "n_evidence": len(v.evidence), "invalid_evidence": bad,
        "loc_top1": v.suspected_service == root, "loc_top3": root in v.ranked_services[:3],
        "cat_ok": v.fault_category == label, "joint": v.suspected_service == root and v.fault_category == label,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--journeys", default=str(REPO / "journeys" / "golden"))
    ap.add_argument("--config", default="dom_only")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--out", default="m4_rca")
    args = ap.parse_args(argv)

    sb = Sandbox.load(args.manifest)
    ctl = SandboxControl(sb)
    oc = OtelClient(sb)
    probe = ReferenceDataProbe(sb)
    agent = RCAAgent()
    llm = RawLogLLMBaseline()
    llm_ok, llm_why = llm.available()
    journeys = load_journeys(args.journeys)
    facts = {j.journey_id: journey_facts(j) for j in journeys}
    muts = [m for m in mutations() if not args.only or m.id in args.only]
    dev = {(m.id, j.journey_id) for m in muts
           for j in [j for j in journeys if exposed(m, facts[j.journey_id])][:2]}
    t_start = time.time()
    runs: list[dict] = []
    clean: Counter = Counter()

    with make_executor(sb, args.config) as ex:
        for j in journeys:                                     # clean control: nothing to explain
            ctl.reset()
            clean[ex.run(j, reset=False).status.value] += 1
        print(f"clean: {dict(clean)}", flush=True)
        for m in muts:
            for j in journeys:
                ctl.reset()
                ctl.apply(m.id)
                res = ex.run(j, reset=False)
                if res.status.value == "passed":
                    runs.append({"mutation": m.id, "journey_id": j.journey_id, "status": "passed"})
                    continue
                t0 = time.perf_counter()
                idx = oc.index(res.run_id)
                t_idx = (time.perf_counter() - t0) * 1e3
                t0 = time.perf_counter()
                diffs = probe.diffs()
                t_probe = (time.perf_counter() - t0) * 1e3
                rec = {"mutation": m.id, "journey_id": j.journey_id, "status": res.status.value,
                       "run_id": res.run_id, "root": m.root_service, "label": m.rca_label,
                       "group": m.group, "heldout_mutation": m.heldout,
                       "exposed": exposed(m, facts[j.journey_id]),
                       "split": "dev" if (m.id, j.journey_id) in dev else "heldout",
                       "n_spans": len(idx.spans), "n_logs": len(idx.logs), "n_diffs": len(diffs),
                       "index_ms": round(t_idx, 2), "probe_ms": round(t_probe, 2), "methods": {}}
                t0 = time.perf_counter()
                v, ctx = agent.analyse(res, idx, j, diffs=diffs)
                rec["agent_ms"] = round((time.perf_counter() - t0) * 1e3, 3)
                rec["methods"]["agent"] = _row(v, invalid_evidence(v, ctx), m.root_service, m.rca_label)
                rec["agent_summary"] = v.summary
                v, ctx = agent.analyse(res, idx, j, diffs=[])
                rec["methods"]["agent_no_probe"] = _row(v, invalid_evidence(v, ctx), m.root_service, m.rca_label)
                ctx0 = RCAContext(index=idx, result=res, diffs=diffs)
                for name, fn in BASELINES.items():
                    v = fn(res, idx, j)
                    rec["methods"][f"baseline:{name}"] = _row(v, invalid_evidence(v, ctx0), m.root_service,
                                                              m.rca_label)
                if llm_ok:
                    v, meta = llm(res, idx, j)
                    r = _row(v, invalid_evidence(v, ctx0), m.root_service, m.rca_label)
                    r["llm"] = meta
                    rec["methods"]["baseline:raw_log_llm"] = r
                runs.append(rec)
            done = [r for r in runs if r["mutation"] == m.id and r["status"] != "passed"]
            ok = sum(r["methods"]["agent"]["joint"] for r in done)
            print(f"  {m.id:<40} non-passing {len(done):>2}  agent joint {ok}/{len(done)}", flush=True)
    ctl.reset()
    leftover = {k: v for k, v in ctl.active().items() if v}

    summary = summarise(runs, llm_ok, llm_why)
    summary.update({
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "git_rev": _git_rev(),
        "python": platform.python_version(), "config": args.config, "journeys": len(journeys),
        "mutations": len(muts), "wall_clock_s": round(time.time() - t_start, 1), "clean_runs": dict(clean),
        "mutations_left_active_after_final_reset": leftover,
    })
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"{args.out}.json").write_text(json.dumps({"summary": summary, "runs": runs}, indent=1))
    (RESULTS / f"{args.out}.md").write_text(render_md(summary))
    print(render_md(summary))
    return 0


def _metrics(rows: list[dict], method: str) -> dict | None:
    rs = [r["methods"][method] for r in rows if method in r["methods"]]
    if not rs:
        return None
    n = len(rs)

    def rate(key):
        k = sum(1 for r in rs if r[key])
        lo_hi = wilson(k, n)
        return {"k": k, "n": n, "rate": round(k / n, 4), "ci95": [round(x, 4) for x in lo_hi] if lo_hi else None}

    n_ev = sum(r["n_evidence"] for r in rs)
    n_bad = sum(len(r["invalid_evidence"]) for r in rs)
    return {
        "loc_top1": rate("loc_top1"), "loc_top3": rate("loc_top3"), "category": rate("cat_ok"),
        "joint": rate("joint"),
        "unknown_rate": round(sum(1 for r in rs if r["service"] == "unknown") / n, 4),
        "evidence_pointers": n_ev, "invalid_pointers": n_bad,
        "verdicts_with_invalid_pointer": sum(1 for r in rs if r["invalid_evidence"]),
        "classified_without_evidence": sum(1 for r in rs if r["category"] != "unknown" and not r["n_evidence"]),
    }


def summarise(runs: list[dict], llm_ok: bool, llm_why: str) -> dict:
    an = [r for r in runs if r["status"] != "passed"]
    s: dict = {
        "fault_runs": len(runs), "non_passing_runs": len(an),
        "non_passing_by_status": dict(Counter(r["status"] for r in an)),
        "non_passing_by_label": dict(Counter(r["label"] for r in an)),
        "non_passing_unexposed": sum(1 for r in an if not r["exposed"]),
        "split_sizes": dict(Counter(r["split"] for r in an)),
        "llm_baseline": {"run": llm_ok, "reason": llm_why},
        "overall": {}, "heldout_split": {}, "per_label": {}, "per_mutation": [], "agent_confusion": {},
    }
    for meth in METHODS:
        if meth == "baseline:raw_log_llm" and not llm_ok:
            s["overall"][meth] = s["heldout_split"][meth] = "not run: " + llm_why
            continue
        s["overall"][meth] = _metrics(an, meth)
        s["heldout_split"][meth] = _metrics([r for r in an if r["split"] == "heldout"], meth)
    for lab in sorted({r["label"] for r in an}):
        s["per_label"][lab] = {m: _metrics([r for r in an if r["label"] == lab], m)
                               for m in METHODS if not (m.endswith("llm") and not llm_ok)}
    by_m = defaultdict(list)
    for r in an:
        by_m[r["mutation"]].append(r)
    for mid, rs in by_m.items():
        a = [r["methods"]["agent"] for r in rs]
        s["per_mutation"].append({
            "mutation": mid, "label": rs[0]["label"], "root": rs[0]["root"], "n": len(rs),
            "agent_joint": sum(x["joint"] for x in a), "agent_loc": sum(x["loc_top1"] for x in a),
            "agent_cat": sum(x["cat_ok"] for x in a),
            "no_probe_joint": sum(r["methods"]["agent_no_probe"]["joint"] for r in rs),
            "agent_wrong": dict(Counter(f"{x['service']}/{x['category']}" for x in a if not x["joint"])),
            **{f"{b}_loc": sum(r["methods"][f"baseline:{b}"]["loc_top1"] for r in rs) for b in BASELINES},
        })
    conf: dict = defaultdict(Counter)
    for r in an:
        conf[r["label"]][r["methods"]["agent"]["category"]] += 1
    s["agent_confusion"] = {k: dict(v) for k, v in conf.items()}
    # paired comparison on localisation: agent vs each baseline (exact McNemar)
    s["mcnemar_loc_top1"] = {}
    for b in BASELINES:
        k = f"baseline:{b}"
        b01 = sum(1 for r in an if r["methods"]["agent"]["loc_top1"] and not r["methods"][k]["loc_top1"])
        b10 = sum(1 for r in an if not r["methods"]["agent"]["loc_top1"] and r["methods"][k]["loc_top1"])
        s["mcnemar_loc_top1"][b] = {"agent_only": b01, "baseline_only": b10, "p": mcnemar_exact(b01, b10)}
    lat = [r["agent_ms"] for r in an]
    s["latency_ms"] = {
        "agent_p50": pct(lat, 50), "agent_p95": pct(lat, 95),
        "index_p50": pct([r["index_ms"] for r in an], 50), "index_p95": pct([r["index_ms"] for r in an], 95),
        "probe_p50": pct([r["probe_ms"] for r in an], 50), "probe_p95": pct([r["probe_ms"] for r in an], 95),
    }
    return s


def _cell(m) -> str:
    if not isinstance(m, dict):
        return "not run"
    return f"{m['rate']:.3f} ({m['k']}/{m['n']})"


def render_md(s: dict) -> str:
    L = [f"# M4 RCA evaluation (mock ERP) @ `{s.get('git_rev')}`", "",
         f"Generated {s.get('generated_at')}, config `{s.get('config')}`, {s.get('journeys')} journeys x "
         f"{s.get('mutations')} faults, wall clock {s.get('wall_clock_s')} s. Clean control: {s.get('clean_runs')}. "
         f"Mutations left active after final reset: {s.get('mutations_left_active_after_final_reset')}.", "",
         f"Fault runs {s['fault_runs']}, non-passing (analysed) {s['non_passing_runs']} "
         f"{s['non_passing_by_status']}; by label {s['non_passing_by_label']}; "
         f"{s['non_passing_unexposed']} non-passing runs were not predicted by the exposure oracle. "
         f"Split: {s['split_sizes']}.", "",
         f"LLM raw-log baseline: {'run' if s['llm_baseline']['run'] else 'NOT RUN - ' + s['llm_baseline']['reason']}.",
         ""]
    for title, key in (("All analysed runs", "overall"), ("Held-out runs only (not seen while writing rules)",
                                                           "heldout_split")):
        L += [f"## {title}", "", "| method | loc top-1 | loc top-3 | category | joint | unknown | "
              "pointers | invalid | verdicts w/ invalid |", "|---|---|---|---|---|---|---|---|---|"]
        for meth, m in s[key].items():
            if not isinstance(m, dict):
                L.append(f"| {meth} | {m} | | | | | | | |")
                continue
            L.append(f"| {meth} | {_cell(m['loc_top1'])} | {_cell(m['loc_top3'])} | {_cell(m['category'])} | "
                     f"{_cell(m['joint'])} | {m['unknown_rate']:.3f} | {m['evidence_pointers']} | "
                     f"{m['invalid_pointers']} | {m['verdicts_with_invalid_pointer']} |")
        L.append("")
    L += ["## Per fault (agent)", "", "| fault | label | root | n | joint | loc | cat | no-probe joint | "
          + " | ".join(f"{b} loc" for b in BASELINES) + " | agent errors |",
          "|---|---|---|---|---|---|---|---|" + "---|" * len(BASELINES) + "---|"]
    for p in s["per_mutation"]:
        L.append(f"| {p['mutation']} | {p['label']} | {p['root']} | {p['n']} | {p['agent_joint']} | "
                 f"{p['agent_loc']} | {p['agent_cat']} | {p['no_probe_joint']} | "
                 + " | ".join(str(p[f'{b}_loc']) for b in BASELINES) + f" | {p['agent_wrong'] or ''} |")
    L += ["", "## Agent category confusion (rows = truth)", "", "```", json.dumps(s["agent_confusion"], indent=1),
          "```", "", "## Paired test, localisation top-1 (exact McNemar)", "", "```",
          json.dumps(s["mcnemar_loc_top1"], indent=1), "```", "", f"Latency (ms): {s['latency_ms']}", ""]
    return "\n".join(L)


if __name__ == "__main__":
    raise SystemExit(main())
