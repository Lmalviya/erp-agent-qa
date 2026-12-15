"""Shadow calibration of Tier-1 semantic grounding on the CLEAN system.

For every element a golden journey touches (actions and UI text checks), the
literal selector is ground truth on the unmutated UI. We additionally run the
semantic scorer *as if the selector were gone* and record whether its top
candidate is the same DOM node, its confidence and margin. This measures Tier-1
accuracy and calibrates the threshold without looking at any drift mutation.

Usage: python benchmarks/grounding_calibration.py [--out benchmarks/results/m3_shadow_calibration.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from erp_qa.core.sandbox import Sandbox  # noqa: E402
from erp_qa.execution.journey_executor import JourneyExecutor, StaticSelectorResolver  # noqa: E402
from erp_qa.grounding.dom import CANDIDATES_JS  # noqa: E402
from erp_qa.grounding.scoring import confidence, describe, score_candidates  # noqa: E402
from erp_qa.journeys.loader import load_journeys  # noqa: E402

THRESHOLDS = [0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7]


class ShadowResolver(StaticSelectorResolver):
    name = "static+shadow"
    heals_assertions = True  # so UI text-check targets are also routed through resolve()

    def __init__(self, min_margin: float = 0.15):
        self.rows: list[dict] = []
        self.min_margin = min_margin
        self.journey = None

    def resolve(self, page, target, timeout_ms, *, kind="click", purpose="action"):
        loc = super().resolve(page, target, timeout_ms, kind=kind, purpose=purpose)
        cands = page.evaluate(CANDIDATES_JS, kind)
        ranked = score_candidates(target, kind, cands)
        conf, margin = confidence(ranked, self.min_margin)
        top_same = False
        if ranked:
            top_same = bool(loc.first.evaluate(
                "(el, i) => el === document.querySelector('[data-qa-cand=\"' + i + '\"]')", ranked[0].cand["idx"]))
        truth_rank = None
        for i, r in enumerate(ranked):
            if loc.first.evaluate("(el, i) => el === document.querySelector('[data-qa-cand=\"' + i + '\"]')",
                                  r.cand["idx"]):
                truth_rank = i + 1
                break
        self.rows.append({"journey": self.journey, "purpose": purpose, "kind": kind, "intent": target.intent,
                          "selector": target.selector, "candidates": len(ranked), "top1_correct": top_same,
                          "truth_rank": truth_rank, "confidence": conf, "margin": margin,
                          "top": describe(ranked[0].cand) if ranked else None,
                          "top_score": ranked[0].score if ranked else None})
        return loc

    def drain(self):
        return []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "benchmarks/results/m3_shadow_calibration.json"))
    args = ap.parse_args()
    sb = Sandbox.load(ROOT / "var/sandbox.json")
    journeys = load_journeys(ROOT / "journeys/golden")
    shadow = ShadowResolver()
    statuses = {}
    with JourneyExecutor(sb, resolver=shadow) as ex:
        for j in journeys:
            shadow.journey = j.journey_id
            statuses[j.journey_id] = ex.run(j).status.value
    rows = shadow.rows
    # unique (selector, intent, kind, purpose) decisions - many journeys reuse the same element
    uniq = {}
    for r in rows:
        uniq.setdefault((r["selector"], r["intent"], r["kind"], r["purpose"]), r)
    sweep = []
    for t in THRESHOLDS:
        acc = [r for r in rows if r["confidence"] >= t]
        sweep.append({"threshold": t, "accepted": len(acc), "accepted_wrong": sum(not r["top1_correct"] for r in acc),
                      "routed_below": len(rows) - len(acc)})
    out = {
        "journeys": len(journeys), "journey_status": statuses,
        "decisions": len(rows), "unique_targets": len(uniq),
        "top1_accuracy": round(sum(r["top1_correct"] for r in rows) / len(rows), 4),
        "unique_top1_accuracy": round(sum(r["top1_correct"] for r in uniq.values()) / len(uniq), 4),
        "threshold_sweep": sweep,
        "unique_targets_detail": sorted(uniq.values(), key=lambda r: (r["top1_correct"], r["confidence"])),
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=2))
    print(json.dumps({k: v for k, v in out.items() if k not in ("unique_targets_detail", "journey_status")}, indent=2))
    for r in out["unique_targets_detail"]:
        print(f"{'OK ' if r['top1_correct'] else 'BAD'} conf={r['confidence']:.3f} m={r['margin']:.3f} "
              f"{r['kind']:6s} {r['selector']:22s} -> {r['top']}")


if __name__ == "__main__":
    main()
