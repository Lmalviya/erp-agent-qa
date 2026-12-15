"""M5 report: tables from ``benchmarks/results/<in>.json`` written by ``run_eval``.

    python -m benchmarks.report [--in m5_eval]

Every number is computed here from recorded runs: per seed, then summarised
across seeds (mean and min-max) and pooled over seeds (k/n with a Wilson 95%
interval). Ground truth comes from ``benchmarks.harness`` and the fault
registry; no component under test sees it.

Outputs ``benchmarks/results/<in>_report.{md,json}``.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from benchmarks.harness import exposed, journey_facts, mutations
from benchmarks.run_m3_eval import mcnemar_exact, pct, wilson
from erp_qa.journeys.loader import load_journeys

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "benchmarks" / "results"
RCA_METHODS = ["agent", "agent_no_probe", "baseline:assertion_owner", "baseline:first_error_span",
               "baseline:most_error_logs"]


def _cls(r: dict, mby: dict) -> str:
    m = mby.get(r["state"])
    if m is None:
        return "clean"
    exp = "_exposed" if r["exposed"] else "_unexposed"
    if m.behavior_preserving:
        return ("heldout_drift" if m.heldout else "drift") + exp
    return "fault" + exp


def _rate(xs: list[bool]) -> dict:
    k, n = sum(xs), len(xs)
    return {"k": k, "n": n, "rate": round(k / n, 4) if n else None, "wilson95": wilson(k, n)}


def _across(per_seed: list[dict]) -> dict:
    """per_seed: list of _rate dicts -> mean / min / max of the rates + pooled rate."""
    rates = [d["rate"] for d in per_seed if d["rate"] is not None]
    k, n = sum(d["k"] for d in per_seed), sum(d["n"] for d in per_seed)
    return {"mean": round(sum(rates) / len(rates), 4) if rates else None,
            "min": min(rates) if rates else None, "max": max(rates) if rates else None,
            "pooled": {"k": k, "n": n, "rate": round(k / n, 4) if n else None, "wilson95": wilson(k, n)}}


def _dev_split(journeys, muts) -> set[tuple[str, str]]:
    """The M4 development runs: first two exposed journeys per fault (rules were written on these)."""
    facts = [(j.journey_id, journey_facts(j)) for j in journeys]
    return {(m.id, jid) for m in muts for jid, f in [x for x in facts if exposed(m, x[1])][:2]}


def build(data: dict, journeys_dir: str) -> dict:
    meta, runs = data["meta"], data["runs"]
    mby = {m.id: m for m in mutations()}
    dev = _dev_split(load_journeys(journeys_dir), mutations())
    seeds, cfgs = meta["seeds"], meta["configs"]
    for r in runs:
        r["class"] = _cls(r, mby)
    S: dict = {"meta": meta, "per_seed": {}, "across_seeds": {}, "rca": {}, "impact": {}, "paired": {},
               "stability": {}, "cost": {}, "per_mutation": []}

    def outcome_metrics(rs: list[dict]) -> dict:
        by = defaultdict(list)
        for r in rs:
            by[r["class"]].append(r["status"] == "passed")
        steps = [x for r in rs for x in r["step_latency_ms"]]
        clean_steps = [x for r in rs if r["class"] == "clean" for x in r["step_latency_ms"]]
        return {
            "clean_pass": _rate(by["clean"]),
            "heal_success_drift": _rate(by["drift_exposed"]),
            "heal_success_heldout_drift": _rate(by["heldout_drift_exposed"]),
            "heal_success_all_drift": _rate(by["drift_exposed"] + by["heldout_drift_exposed"]),
            "false_pass_fault_exposed": _rate(by["fault_exposed"]),
            "unexposed_pass": _rate(by["drift_unexposed"] + by["heldout_drift_unexposed"] + by["fault_unexposed"]),
            "step_latency_ms_p50": pct(steps, 50), "step_latency_ms_p95": pct(steps, 95),
            "clean_step_latency_ms_p50": pct(clean_steps, 50),
        }

    rate_keys = ["clean_pass", "heal_success_drift", "heal_success_heldout_drift", "heal_success_all_drift",
                 "false_pass_fault_exposed", "unexposed_pass"]
    for cfg in cfgs:
        S["per_seed"][cfg] = {s: outcome_metrics([r for r in runs if r["config"] == cfg and r["seed"] == s])
                              for s in seeds}
        ps = S["per_seed"][cfg]
        S["across_seeds"][cfg] = {k: _across([ps[s][k] for s in seeds]) for k in rate_keys}
        for k in ("step_latency_ms_p50", "step_latency_ms_p95", "clean_step_latency_ms_p50"):
            vals = [ps[s][k] for s in seeds if ps[s][k] is not None]
            S["across_seeds"][cfg][k] = {"mean": round(sum(vals) / len(vals), 2) if vals else None,
                                         "min": min(vals, default=None), "max": max(vals, default=None)}
        allr = [r for r in runs if r["config"] == cfg]
        steps = [x for r in allr for x in r["step_latency_ms"]]
        S["across_seeds"][cfg]["step_latency_ms_pooled_p50"] = pct(steps, 50)

        # ---- tokens / cost / Tier-2 routing
        recs = [g for r in allr for g in r["grounding"]]
        t2 = [g for g in recs if g.get("tier2") in ("ok", "rejected", "error")]
        n = len(allr) or 1
        S["cost"][cfg] = {
            "runs": len(allr),
            "grounding_decisions": len(recs),
            "routed_below_threshold": sum(g.get("tier") in (None, 2) and g.get("purpose") != "api_field" for g in recs),
            "tier2_status": dict(Counter(g.get("tier2") for g in recs if g.get("tier2") != "not_needed")),
            "tier2_calls": len(t2),
            "tier2_ok": sum(g["tier2"] == "ok" for g in t2),
            "tier2_candidates_p50": pct([g.get("candidates") or 0 for g in t2], 50),
            "tier2_latency_ms_p50": pct([g["tier2_latency_ms"] for g in t2 if g.get("tier2_latency_ms")], 50),
            "tier2_seconds_total": round(sum(g.get("tier2_latency_ms") or 0 for g in t2) / 1e3, 1),
            "tokens_in_total": sum(g.get("tokens_in") or 0 for g in recs),
            "tokens_out_total": sum(g.get("tokens_out") or 0 for g in recs),
            "tokens_in_per_run": round(sum(g.get("tokens_in") or 0 for g in recs) / n, 2),
            "tokens_out_per_run": round(sum(g.get("tokens_out") or 0 for g in recs) / n, 2),
            "rca_llm_tokens": 0,
            "paid_api_calls": sum(1 for _ in t2) if meta["tier2"]["backend"] == "claude" and cfg == "hybrid_rca" else 0,
            "journey_duration_ms_p50": pct([r["duration_ms"] for r in allr], 50),
        }

    # ---- paired comparisons (pooled over seeds): same seed, state, journey
    idx = {(r["config"], r["seed"], r["state"], r["journey_id"]): r for r in runs}
    for a, b in [("static", "dom_only"), ("static", "hybrid_rca"), ("dom_only", "hybrid_rca")]:
        if a not in cfgs or b not in cfgs:
            continue
        for scope in ("drift_exposed", "heldout_drift_exposed"):
            pairs = [(idx[(a, *k[1:])], r) for k, r in idx.items()
                     if k[0] == b and r["class"] == scope and (a, *k[1:]) in idx]
            bb = sum(x["status"] != "passed" and y["status"] == "passed" for x, y in pairs)
            cc = sum(x["status"] == "passed" and y["status"] != "passed" for x, y in pairs)
            S["paired"][f"{b} vs {a}: {scope}"] = {"pairs": len(pairs), f"only_{b}": bb, f"only_{a}": cc,
                                                   "mcnemar_exact_p": mcnemar_exact(bb, cc)}

    # ---- stability across seeds: same (config, state, journey), different status
    cell: dict = defaultdict(set)
    for r in runs:
        cell[(r["config"], r["state"], r["journey_id"])].add(r["status"])
    for cfg in cfgs:
        cs = {k: v for k, v in cell.items() if k[0] == cfg}
        flaky = sorted(f"{k[1]} / {k[2]}: {sorted(v)}" for k, v in cs.items() if len(v) > 1)
        S["stability"][cfg] = {"cells": len(cs), "cells_with_differing_status": len(flaky), "examples": flaky[:10]}

    # ---- RCA (hybrid_rca, non-passing runs under a fault)
    if "hybrid_rca" in cfgs:
        rr = [r for r in runs if r["config"] == "hybrid_rca" and "rca" in r]
        fault = [r for r in rr if r["state"] in mby]
        clean_nonpass = [r for r in rr if r["state"] == "clean"]

        def rca_metrics(rs: list[dict], meth: str) -> dict:
            ms = [r["rca"]["methods"][meth] for r in rs]
            return {"loc_top1": _rate([m["loc_top1"] for m in ms]), "loc_top3": _rate([m["loc_top3"] for m in ms]),
                    "category": _rate([m["cat_ok"] for m in ms]), "joint": _rate([m["joint"] for m in ms]),
                    "evidence_pointers": sum(m["n_evidence"] for m in ms),
                    "invalid_pointers": sum(len(m["invalid_evidence"]) for m in ms)}

        S["rca"] = {
            "analysed_runs": len(fault), "nonpassing_clean_runs": len(clean_nonpass),
            "analysed_by_label": dict(Counter(mby[r["state"]].rca_label for r in fault)),
            "per_seed": {s: {m: rca_metrics([r for r in fault if r["seed"] == s], m) for m in RCA_METHODS}
                         for s in seeds},
            "pooled": {m: rca_metrics(fault, m) for m in RCA_METHODS},
            "pooled_heldout": {m: rca_metrics([r for r in fault if (r["state"], r["journey_id"]) not in dev], m)
                               for m in RCA_METHODS},
            "per_label": {lab: rca_metrics([r for r in fault if mby[r["state"]].rca_label == lab], "agent")
                          for lab in sorted({mby[r["state"]].rca_label for r in fault})},
            "latency_ms": {
                "index_p50": pct([r["rca"]["index_ms"] for r in fault], 50),
                "probe_p50": pct([r["rca"]["probe_ms"] for r in fault], 50),
                "agent_p50": pct([r["rca"]["agent_ms"] for r in fault], 50),
                "agent_p95": pct([r["rca"]["agent_ms"] for r in fault], 95)},
        }
        for meth in RCA_METHODS[1:]:
            a1 = sum(r["rca"]["methods"]["agent"]["joint"] and not r["rca"]["methods"][meth]["joint"] for r in fault)
            b1 = sum(not r["rca"]["methods"]["agent"]["joint"] and r["rca"]["methods"][meth]["joint"] for r in fault)
            S["rca"].setdefault("mcnemar_joint", {})[meth] = {"agent_only": a1, "other_only": b1,
                                                              "p": mcnemar_exact(a1, b1)}
        S["rca"]["across_seeds"] = {m: {k: _across([S["rca"]["per_seed"][s][m][k] for s in seeds])
                                        for k in ("loc_top1", "loc_top3", "category", "joint")}
                                    for m in RCA_METHODS}

    # ---- impact (per seed; config-independent)
    imp = data.get("impact", [])
    if imp:
        names = ["impact", "impact_no_process", "keyword", "random"]
        keys = ["recall@5", "recall@10", "precision@5", "precision@10", "selection_recall", "skipped_ratio"]
        S["impact"] = {"seeds": [i["seed"] for i in imp], "per_seed": {i["seed"]: i["aggregate"] for i in imp},
                       "across_seeds": {n: {k: {"mean": round(sum(i["aggregate"][n][k] for i in imp) / len(imp), 4),
                                                "min": min(i["aggregate"][n][k] for i in imp),
                                                "max": max(i["aggregate"][n][k] for i in imp)} for k in keys}
                                        for n in names}}

    # ---- per mutation (pooled over seeds)
    for state in meta["states"]:
        e = {"state": state, "label": mby[state].rca_label if state in mby else "clean",
             "heldout": bool(state in mby and mby[state].heldout)}
        for cfg in cfgs:
            rs = [r for r in runs if r["config"] == cfg and r["state"] == state]
            exp = [r for r in rs if r["exposed"] or state == "clean"]
            e[cfg] = {"exposed_runs": len(exp), "exposed_status": dict(Counter(r["status"] for r in exp)),
                      "unexposed_nonpass": sum(r["status"] != "passed" for r in rs if r["exposed"] is False),
                      "heal_methods": dict(Counter(g["method"] for r in exp for g in r["grounding"]
                                                   if g.get("healed")))}
            if cfg == "hybrid_rca":
                ar = [r for r in rs if "rca" in r]
                e[cfg]["rca_joint"] = f"{sum(r['rca']['methods']['agent']['joint'] for r in ar)}/{len(ar)}"
        S["per_mutation"].append(e)

    # ---- reference: local raw-log LLM RCA baseline (M4 replay), if present
    llm = RESULTS / "m4_rca_llm_local.json"
    if llm.exists():
        sm = json.loads(llm.read_text())["summary"]
        S["reference_llm_rca"] = {"file": "benchmarks/results/m4_rca_llm_local.md", "model": sm.get("model"),
                                  "overall": sm.get("overall", {}).get("baseline:raw_log_llm_local"),
                                  "latency_s": sm.get("llm_latency_s"),
                                  "tokens": sm.get("llm_tokens")}
    return S


# --------------------------------------------------------------------------- markdown
def _p(d: dict | None) -> str:
    if not d or d.get("rate") is None:
        return "n/a"
    lo, hi = d["wilson95"]
    return f"{d['rate']:.3f} ({d['k']}/{d['n']}; {lo:.3f}–{hi:.3f})"


def _a(d: dict) -> str:
    if d["mean"] is None:
        return "n/a"
    return f"{d['mean']:.3f} [{d['min']:.3f}–{d['max']:.3f}]"


def render_md(S: dict) -> str:
    m, cfgs = S["meta"], S["meta"]["configs"]
    t2 = m["tier2"]
    L = ["# M5 end-to-end benchmark", "",
         f"Generated {m['generated_at']} at git `{m['git_rev']}` by `python -m benchmarks.run_eval` + "
         f"`python -m benchmarks.report`. Seeds {m['seeds']}; {m['journeys']} journeys x {len(m['states'])} states "
         f"(clean + {len(m['states']) - 1} faults) per configuration and seed. Tier-1 threshold {m['threshold']}. "
         f"Tier 2: `{t2['backend']}` `{t2['model']}` ({'available' if t2['available'] else 'UNAVAILABLE: ' + t2['reason']}). "
         f"Mutations left active after the final reset: {m['mutations_left_active_after_final_reset'] or 'none'}.", "",
         "Cells: **pooled over seeds** as rate (k/n; Wilson 95%), and **across seeds** as mean [min–max] of the "
         "per-seed rates. A seed changes the run order and the impact random baseline; the system itself is "
         "deterministic.", "",
         "## Outcomes (pass/fail decided only by deterministic assertions)", "",
         "| Metric | " + " | ".join(cfgs) + " |", "|---|" + "---|" * len(cfgs)]
    labels = {"clean_pass": "Clean pass rate (1 - false alarms)",
              "heal_success_drift": "Heal success, drift faults (exposed runs pass)",
              "heal_success_heldout_drift": "Heal success, held-out drift faults",
              "heal_success_all_drift": "Heal success, all drift",
              "false_pass_fault_exposed": "**False-pass rate** (real fault exposed, run passed)",
              "unexposed_pass": "Pass rate on runs a fault does not touch"}
    for k, lab in labels.items():
        L.append(f"| {lab} | " + " | ".join(_p(S["across_seeds"][c][k]["pooled"]) for c in cfgs) + " |")
        L.append("| &nbsp;&nbsp;across seeds | " + " | ".join(_a(S["across_seeds"][c][k]) for c in cfgs) + " |")
    L.append("| Median step latency, ms (pooled) | " + " | ".join(
        str(S["across_seeds"][c]["step_latency_ms_pooled_p50"]) for c in cfgs) + " |")
    L.append("| &nbsp;&nbsp;per-seed p50 / p95, mean | " + " | ".join(
        f"{S['across_seeds'][c]['step_latency_ms_p50']['mean']} / {S['across_seeds'][c]['step_latency_ms_p95']['mean']}"
        for c in cfgs) + " |")
    L.append("| Median clean-run step latency, ms (mean over seeds) | " + " | ".join(
        str(S["across_seeds"][c]["clean_step_latency_ms_p50"]["mean"]) for c in cfgs) + " |")
    L += ["", "## Paired comparisons (pooled over seeds, exact McNemar)", "", "| Comparison | Pairs | Only first passes | "
          "Only second passes | p |", "|---|---|---|---|---|"]
    for k, v in S["paired"].items():
        vals = [x for kk, x in v.items() if kk.startswith("only_")]
        L.append(f"| {k} | {v['pairs']} | {vals[0]} | {vals[1]} | {v['mcnemar_exact_p']:.3g} |")

    if S["rca"]:
        R = S["rca"]
        L += ["", "## Root-cause analysis (hybrid_rca, every non-passing run under a fault)", "",
              f"{R['analysed_runs']} analysed runs ({R['analysed_by_label']}); non-passing clean runs: "
              f"{R['nonpassing_clean_runs']}. Held-out = runs other than the two per fault the rules were written on "
              f"(M4).", "",
              "| Method | Top-1 service | Top-3 service | Fault class | Service and class | Held-out service and class "
              "| Invalid pointers |", "|---|---|---|---|---|---|---|"]
        for meth in RCA_METHODS:
            p, h = R["pooled"][meth], R["pooled_heldout"][meth]
            L.append(f"| {meth} | {_p(p['loc_top1'])} | {_p(p['loc_top3'])} | {_p(p['category'])} | {_p(p['joint'])} | "
                     f"{_p(h['joint'])} | {p['invalid_pointers']} / {p['evidence_pointers']} |")
        L += ["", "Across seeds, agent: " + ", ".join(f"{k} {_a(v)}" for k, v in R["across_seeds"]["agent"].items()),
              "", "Agent by fault class (service and class): " + ", ".join(
                  f"{k} {_p(v['joint'])}" for k, v in R["per_label"].items()), "",
              "Paired (joint), agent vs: " + ", ".join(
                  f"{k} {v['agent_only']}/{v['other_only']} p={v['p']:.2g}" for k, v in R["mcnemar_joint"].items()),
              "", f"RCA latency (ms): {R['latency_ms']}"]
        ref = S.get("reference_llm_rca")
        if ref and ref.get("overall"):
            o = ref["overall"]
            L += ["", f"Reference, not re-run here: raw-log LLM RCA baseline on a local model, M4 replay "
                      f"([`m4_rca_llm_local.md`](m4_rca_llm_local.md)): service and class {o['joint']['rate']:.3f} "
                      f"({o['joint']['k']}/{o['joint']['n']}), top-1 service {o['loc_top1']['rate']:.3f}."]

    if S["impact"]:
        I = S["impact"]
        names = list(I["across_seeds"])
        L += ["", "## Impact analysis (which journeys a change can break; config-independent)", "",
              f"Seeds {I['seeds']}; mean over the change manifests, then mean [min–max] across seeds. Recall/Precision@K "
              "are exact expectations under random tie-breaking.", "",
              "| Metric | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
        for k in next(iter(I["across_seeds"].values())):
            L.append(f"| {k} | " + " | ".join(_a(I["across_seeds"][n][k]) for n in names) + " |")

    L += ["", "## Tokens, cost and Tier-2 routing (all seeds)", "", "| | " + " | ".join(cfgs) + " |",
          "|---|" + "---|" * len(cfgs)]
    for k in next(iter(S["cost"].values())):
        L.append(f"| {k} | " + " | ".join(str(S["cost"][c][k]) for c in cfgs) + " |")
    L += ["", "Tokens are Tier-2 VLM tokens as reported by the serving backend; the RCA agent uses no model. "
          "`paid_api_calls` counts calls to a metered API; a local model has no per-token price, so its cost is "
          "given as compute time (`tier2_seconds_total`) on the machine below, not in dollars.", "",
          "## Stability across seeds", "", "| Config | Cells | Cells whose status differs between seeds |",
          "|---|---|---|"]
    for c in cfgs:
        st = S["stability"][c]
        L.append(f"| {c} | {st['cells']} | {st['cells_with_differing_status']} |")
    for c in cfgs:
        if S["stability"][c]["examples"]:
            L.append(f"\n{c}: " + "; ".join(S["stability"][c]["examples"]))
    L += ["", "## Per fault (pooled over seeds)", "", "| State | Label | Held-out | " + " | ".join(cfgs) + " |",
          "|---|---|---|" + "---|" * len(cfgs)]
    for e in S["per_mutation"]:
        cells = []
        for c in cfgs:
            d = e[c]
            s = f"{d['exposed_status']}"
            if d["heal_methods"]:
                s += f" healed by {d['heal_methods']}"
            if d["unexposed_nonpass"]:
                s += f"; unexposed non-pass {d['unexposed_nonpass']}"
            if d.get("rca_joint") and d["rca_joint"] != "0/0":
                s += f"; RCA {d['rca_joint']}"
            cells.append(s)
        L.append(f"| `{e['state']}` | {e['label']} | {'yes' if e['heldout'] else ''} | " + " | ".join(cells) + " |")
    L += ["", f"Machine: {m['machine']}, Python {m['python']}. Wall clock of the last `run_eval` invocation: "
          f"{m['wall_clock_s_this_invocation']} s (a resumed run counts only its own part).", ""]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", default="m5_eval")
    ap.add_argument("--journeys", default=str(REPO / "journeys" / "golden"))
    args = ap.parse_args(argv)
    data = json.loads((RESULTS / f"{args.inp}.json").read_text())
    S = build(data, args.journeys)
    (RESULTS / f"{args.inp}_report.json").write_text(json.dumps(S, indent=1, default=str))
    md = render_md(S)
    (RESULTS / f"{args.inp}_report.md").write_text(md)
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
