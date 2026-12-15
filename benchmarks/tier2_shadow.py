"""M5 ablation: Tier-2 VLM accuracy in shadow mode on the CLEAN system.

In the end-to-end suite Tier 2 is reached only by decisions Tier 1 cannot
settle, which on our fault suite is a single target on a single page. That says
little about the VLM. Here every element a golden journey touches is grounded
twice *as if its selector were gone*:

* Tier 1: top candidate of the DOM/accessibility scorer;
* Tier 2: the VLM sees the same top-K candidates as numbered marks on a
  screenshot (the production prompt and answer set) and picks one or none.

Ground truth is the element the literal selector matches on the unmutated UI
(same protocol as ``grounding_calibration``). Journeys run with the static
resolver, so the shadow answers never affect the run.

    python -m benchmarks.tier2_shadow [--tier2 ollama|claude] [--limit N]

Outputs ``benchmarks/results/m5_tier2_shadow.{json,md}``.
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path

from benchmarks.run_baseline import _git_rev
from benchmarks.run_m3_eval import pct, wilson
from erp_qa.core.sandbox import Sandbox
from erp_qa.execution.journey_executor import JourneyExecutor, StaticSelectorResolver
from erp_qa.grounding.dom import CANDIDATES_JS, MARKS_ADD_JS, MARKS_REMOVE_JS
from erp_qa.grounding.scoring import confidence, describe, score_candidates
from erp_qa.grounding.tier2 import ClaudeTier2, OllamaTier2
from erp_qa.journeys.loader import load_journeys

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "benchmarks" / "results"
SAME = "(el, i) => el === document.querySelector('[data-qa-cand=\"' + i + '\"]')"


class Tier2ShadowResolver(StaticSelectorResolver):
    name = "static+tier2-shadow"
    heals_assertions = True  # route UI text-check targets through resolve() too

    def __init__(self, tier2, *, top_k: int = 8, min_margin: float = 0.15, threshold: float = 0.5,
                 limit: int | None = None, max_per_target: int | None = None):
        self.tier2, self.top_k, self.min_margin, self.threshold, self.limit = tier2, top_k, min_margin, threshold, limit
        self.max_per_target = max_per_target
        self.seen: dict[tuple, int] = {}
        self.rows: list[dict] = []
        self.journey = None

    def resolve(self, page, target, timeout_ms, *, kind="click", purpose="action"):
        loc = super().resolve(page, target, timeout_ms, kind=kind, purpose=purpose)
        if self.limit is not None and len(self.rows) >= self.limit:
            return loc
        key = (target.selector, target.intent, kind, purpose)
        if self.max_per_target is not None and self.seen.get(key, 0) >= self.max_per_target:
            return loc
        self.seen[key] = self.seen.get(key, 0) + 1
        ranked = score_candidates(target, kind, page.evaluate(CANDIDATES_JS, kind))
        conf, margin = confidence(ranked, self.min_margin)
        top = [r.cand for r in ranked[: self.top_k]]
        truth = next((c["idx"] for c in top if loc.first.evaluate(SAME, c["idx"])), None)
        row = {"journey": self.journey, "purpose": purpose, "kind": kind, "intent": target.intent,
               "selector": target.selector, "candidates": len(ranked), "offered": len(top),
               "truth_in_offered": truth is not None,
               "tier1_correct": bool(top) and top[0]["idx"] == truth, "tier1_confidence": conf,
               "tier1_margin": margin, "tier1_routes": conf < self.threshold}
        if top:
            for c in top:
                c["_desc"] = describe(c)
            try:
                page.evaluate(MARKS_ADD_JS, top)
                shot = page.screenshot(type="png")
            finally:
                page.evaluate(MARKS_REMOVE_JS)
            ch = self.tier2.choose(screenshot_png=shot, target=target, kind=kind, candidates=top)
            row.update(tier2_status=ch.status, tier2_index=ch.index, tier2_correct=ch.status == "ok" and ch.index == truth,
                       tier2_wrong=ch.status == "ok" and ch.index != truth, tier2_latency_ms=ch.latency_ms,
                       tokens_in=ch.tokens_in, tokens_out=ch.tokens_out, tier2_detail=(ch.detail or "")[:200])
        else:
            row.update(tier2_status="no_candidates", tier2_correct=False, tier2_wrong=False)
        self.rows.append(row)
        return loc

    def drain(self):
        return []


def _r(rows, key) -> dict:
    k, n = sum(bool(r.get(key)) for r in rows), len(rows)
    return {"k": k, "n": n, "rate": round(k / n, 4) if n else None, "wilson95": wilson(k, n)}


def summarise(rows: list[dict]) -> dict:
    uniq: dict = {}
    for r in rows:
        uniq.setdefault((r["selector"], r["intent"], r["kind"], r["purpose"]), []).append(r)
    routed = [r for r in rows if r["tier1_routes"]]
    ok = [r for r in rows if r["tier2_status"] == "ok"]
    multi = [r for r in rows if r["offered"] > 1]
    return {
        "position_bias": {"answers": len(ok), "answered_index_0": sum(r["tier2_index"] == 0 for r in ok),
                          "correct_answers_at_index_0": sum(r["tier2_correct"] and r["tier2_index"] == 0 for r in ok),
                          "correct_answers": sum(r["tier2_correct"] for r in ok)},
        "multi_candidate": {"decisions": len(multi), "tier2_correct": sum(r["tier2_correct"] for r in multi),
                            "tier2_wrong": sum(r["tier2_wrong"] for r in multi),
                            "tier1_correct": sum(r["tier1_correct"] for r in multi)},
        "decisions": len(rows), "unique_targets": len(uniq),
        "truth_in_offered": _r(rows, "truth_in_offered"),
        "tier1_top1_correct": _r(rows, "tier1_correct"),
        "tier2_correct": _r(rows, "tier2_correct"), "tier2_wrong": _r(rows, "tier2_wrong"),
        "tier2_status": dict(Counter(r["tier2_status"] for r in rows)),
        "routed_by_tier1": len(routed),
        "on_routed": {"tier1_top1_correct": _r(routed, "tier1_correct"), "tier2_correct": _r(routed, "tier2_correct"),
                      "tier2_wrong": _r(routed, "tier2_wrong")},
        "per_target": [{"selector": k[0], "intent": k[1], "kind": k[2], "purpose": k[3], "n": len(v),
                        "offered_p50": pct([r["offered"] for r in v], 50),
                        "tier1_correct": sum(r["tier1_correct"] for r in v),
                        "tier2_correct": sum(r["tier2_correct"] for r in v),
                        "tier2_wrong": sum(r["tier2_wrong"] for r in v),
                        "tier2_status": dict(Counter(r["tier2_status"] for r in v))} for k, v in uniq.items()],
        "tier2_latency_ms_p50": pct([r["tier2_latency_ms"] for r in rows if r.get("tier2_latency_ms")], 50),
        "tier2_latency_ms_p95": pct([r["tier2_latency_ms"] for r in rows if r.get("tier2_latency_ms")], 95),
        "tokens_in_p50": pct([r["tokens_in"] for r in rows if r.get("tokens_in")], 50),
        "tokens_out_p50": pct([r["tokens_out"] for r in rows if r.get("tokens_out")], 50),
        "tokens_in_total": sum(r.get("tokens_in") or 0 for r in rows),
        "tokens_out_total": sum(r.get("tokens_out") or 0 for r in rows),
    }


def _f(d: dict) -> str:
    if not d["n"]:
        return "n/a"
    lo, hi = d["wilson95"]
    return f"{d['rate']:.3f} ({d['k']}/{d['n']}; {lo:.3f}–{hi:.3f})"


def render_md(meta: dict, s: dict) -> str:
    L = ["# M5 ablation: Tier-2 VLM in shadow mode (clean system)", "",
         f"Generated {meta['generated_at']} at git `{meta['git_rev']}` by `python -m benchmarks.tier2_shadow`. "
         f"Tier 2: `{meta['backend']}` `{meta['model']}`; top-{meta['top_k']} Tier-1 candidates offered; "
         f"at most {meta['max_per_target'] or 'all'} decisions per distinct target (the first journeys that touch it); "
         f"{meta['journeys']} journeys; wall clock {meta['wall_clock_s']} s. Journey outcomes (static resolver, "
         f"unaffected by the shadow): {meta['journey_status']}.", "",
         f"{s['decisions']} grounding decisions over {s['unique_targets']} distinct targets. Ground truth: the element the "
         "literal selector matches on the unmutated page. Tier 2 can only be right if the truth is among the offered "
         "candidates.", "",
         "| Metric | Value |", "|---|---|",
         f"| Truth among offered candidates | {_f(s['truth_in_offered'])} |",
         f"| Tier-1 top candidate correct | {_f(s['tier1_top1_correct'])} |",
         f"| **Tier-2 VLM correct** | {_f(s['tier2_correct'])} |",
         f"| **Tier-2 VLM wrong pick** (would mis-ground if trusted) | {_f(s['tier2_wrong'])} |",
         f"| Tier-2 answer status | {s['tier2_status']} |",
         f"| Decisions with more than one candidate: Tier-1 correct / VLM correct / VLM wrong | "
         f"{s['multi_candidate']['tier1_correct']} / {s['multi_candidate']['tier2_correct']} / "
         f"{s['multi_candidate']['tier2_wrong']} of {s['multi_candidate']['decisions']} |",
         f"| Position bias: answers naming candidate index 0 (lowest DOM index) | "
         f"{s['position_bias']['answered_index_0']} of {s['position_bias']['answers']}; correct answers at index 0: "
         f"{s['position_bias']['correct_answers_at_index_0']} of {s['position_bias']['correct_answers']} |",
         f"| Decisions Tier 1 would route to Tier 2 (confidence < τ) | {s['routed_by_tier1']} |",
         f"| On those: Tier-1 top correct / VLM correct / VLM wrong | {_f(s['on_routed']['tier1_top1_correct'])} / "
         f"{_f(s['on_routed']['tier2_correct'])} / {_f(s['on_routed']['tier2_wrong'])} |",
         f"| VLM latency p50 / p95 (ms) | {s['tier2_latency_ms_p50']} / {s['tier2_latency_ms_p95']} |",
         f"| Tokens per call p50 in / out | {s['tokens_in_p50']} / {s['tokens_out_p50']} |",
         f"| Tokens total in / out | {s['tokens_in_total']} / {s['tokens_out_total']} |", "",
         "## Per target", "", "| Selector | Kind | Purpose | n | offered p50 | Tier-1 correct | VLM correct | VLM wrong "
         "| VLM status |", "|---|---|---|---|---|---|---|---|---|"]
    for t in sorted(s["per_target"], key=lambda t: (t["tier2_correct"] - t["n"], t["selector"])):
        L.append(f"| `{t['selector']}` | {t['kind']} | {t['purpose']} | {t['n']} | {t['offered_p50']} | "
                 f"{t['tier1_correct']} | {t['tier2_correct']} | {t['tier2_wrong']} | {t['tier2_status']} |")
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--journeys", default=str(REPO / "journeys" / "golden"))
    ap.add_argument("--tier2", choices=["ollama", "claude"], default="ollama")
    ap.add_argument("--tier2-model")
    ap.add_argument("--top-k", type=int, default=8)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--max-per-target", type=int, default=5,
                    help="VLM calls per distinct target (first N journeys that touch it); 0 = no cap")
    ap.add_argument("--out", default="m5_tier2_shadow")
    ap.add_argument("--rerender", action="store_true", help="rebuild summary + markdown from the saved JSON rows")
    args = ap.parse_args(argv)
    if args.rerender:
        d = json.loads((RESULTS / f"{args.out}.json").read_text())
        d["summary"] = summarise(d["rows"])
        (RESULTS / f"{args.out}.json").write_text(json.dumps(d, indent=1))
        (RESULTS / f"{args.out}.md").write_text(render_md(d["meta"], d["summary"]))
        print(render_md(d["meta"], d["summary"]))
        return 0
    tier2 = OllamaTier2(args.tier2_model) if args.tier2 == "ollama" else ClaudeTier2(args.tier2_model)
    ok, why = tier2.available()
    if not ok:
        print(f"Tier 2 backend unavailable: {why}. Nothing measured.")
        return 2
    sb = Sandbox.load(args.manifest)
    journeys = load_journeys(args.journeys)
    shadow = Tier2ShadowResolver(tier2, top_k=args.top_k, limit=args.limit,
                                 max_per_target=args.max_per_target or None)
    t0, status = time.time(), {}
    with JourneyExecutor(sb, resolver=shadow) as ex:
        for j in journeys:
            shadow.journey = j.journey_id
            status[j.journey_id] = ex.run(j).status.value
            print(f"  {j.journey_id}: {len(shadow.rows)} decisions so far", flush=True)
    meta = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "git_rev": _git_rev(), "backend": tier2.name,
            "model": tier2.model, "top_k": args.top_k, "journeys": len(journeys),
            "max_per_target": args.max_per_target or None,
            "journey_status": dict(Counter(status.values())), "wall_clock_s": round(time.time() - t0, 1)}
    s = summarise(shadow.rows)
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"{args.out}.json").write_text(json.dumps({"meta": meta, "summary": s, "rows": shadow.rows}, indent=1))
    md = render_md(meta, s)
    (RESULTS / f"{args.out}.md").write_text(md)
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
