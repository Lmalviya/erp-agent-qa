# FAIL-005 · Hybrid's extra heals came from a position bias, not visual grounding

* **Milestone:** M5
* **Category:** Evaluation validity / misleading metric
* **Found by:** the Tier-2 shadow ablation ([`m5_tier2_shadow.md`](../../../benchmarks/results/m5_tier2_shadow.md))
* **Related:** [ADR-002](../decisions/ADR-002_hybrid_grounding_routing.md), [M5 report](../milestones/M5_final_benchmark_retrospective.md) §3.2/§3.5,
  trade-offs §15

## Symptom

In the end-to-end suite (`m5_eval_report.md`), `hybrid_rca` healed **201/201** held-out drift runs; `dom_only` healed 150/201. All
51 extra heals were the same Tier-2 decision: `ui.customer_select_relabelled`, where the customer dropdown becomes "Sold-to party"
`#client-picker`. The local VLM (Qwen2.5-VL-3B Q4_K_M) chose correctly 51/51 times, with a plausible reason. Read naively, the hybrid
agent beats DOM-only with p = 8.9e-16.

## Investigation

* That decision has only **2 candidates**, and it is the same page every time. 51 calls are therefore one decision repeated 51 times.
* The shadow ablation made the same VLM choose on 52 clean-suite decisions (11 targets, at most 5 each), with the literal selector as
  truth. Tier 1 was right on 50/52.
* The VLM's results:
  * **15/52 correct** and **34/52 wrong picks**; 3 rejected.
  * Multi-candidate decisions: **5/42 correct**.
  * **37 of its 49 answers were candidate index 0**, the first candidate in DOM order. **All 15 correct answers were index 0**. The 12
    answers with another index were all wrong.
  * Its free-text `reason` often described the right element while `index` named another. The schema asks for `index` before
    `reason`, so a small model commits to a number before it reasons.
* `#customer-select` / `#client-picker` is candidate 0 on the order form. The suite's 51/51 heals are therefore what a
  "pick the first box" policy would also produce.

## Root cause

* **The VLM:** a small, 4-bit model with a strong position bias over numbered marks. Tier-1 abstentions are exactly the cases a model
  needs to be good at, so this is a capability problem, not a prompt typo.
* **The evaluation:** the suite has a single drift that reaches Tier 2, with 2 candidates. It could not tell skill from bias. The
  per-fault table showed "healed by vlm: 51". That was correct as a count and misleading as evidence.

## Why no false pass resulted

Pass/fail never depends on the grounder (ADR-002, rule 2). A wrong pick on an action changes what was ordered or confirmed, and the DB
and API assertions then fail. A wrong pick on a read returns other text, and the deterministic comparison fails. In the suite, Tier 2
never picked wrongly, because the bias pointed at the right element. The shadow's 34 wrong picks were never acted on. False passes
stayed at 0/297 in every configuration.

## Fix (what changed)

* **Reporting.** The README and the M5 report no longer present hybrid's held-out heal rate as a VLM capability. They give the shadow
  accuracy next to it and state the position-bias explanation.
* **Measurement kept.** `benchmarks/tier2_shadow.py` is now part of the benchmark. Any Tier-2 backend should be shadow-measured before
  it is trusted.
* **Not changed:** the prompt and schema (for example, `reason` before `index`, or shuffled numbering). Changing them after seeing these
  52 decisions would tune on the evaluation data. These are logged as deferred work, together with a consistency gate: ask twice with
  permuted numbering and accept only if the two answers agree.

## Regression guard

* The shadow ablation reports `tier2_wrong` and per-target results. A backend with `tier2_wrong` > 0 on clean pages should not be
  enabled without the consistency gate.
* `tests/unit/test_grounding.py::test_ollama_tier2_accepts_only_offered_candidates` guards the closed answer set. It cannot guard
  *which* offered candidate is chosen, and that is why the shadow ablation exists.

## Lesson

**A perfect score on one repeated decision is a sample of one.** Before crediting a model with a heal, count the *distinct* decisions
it made and measure it where the truth is known. Here the cheap ablation (28 min) overturned the headline comparison.
