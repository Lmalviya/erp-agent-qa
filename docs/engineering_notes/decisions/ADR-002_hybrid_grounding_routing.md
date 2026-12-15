# ADR-002 · Hybrid grounding: Tier-1/Tier-2 routing, healing scope and false-pass bounding

* **Status:** Accepted (Milestone 3, 2026-12-15)
* **Related:** [ADR-004](ADR-004_fault_injection_and_ground_truth.md), [FAIL-003](../failures_and_postmortems/FAIL-003_value_text_used_as_element_name.md),
  [M3 report](../milestones/M3_impact_and_self_healing_report.md), code in `src/erp_qa/grounding/`

## Context

The M2 static baseline broke on 180/180 exposed runs under breaking drift (69.8 % of all drift-exposed runs). M3 must heal
behaviour-preserving drift *without* weakening fault detection (rule 2: an LLM never decides pass/fail), log exactly how each element
was found, and keep VLM/LLM calls rare, because each one costs latency and money. No API key is available in the development
environment, so the design must be honest when Tier 2 cannot run.

## Decisions

1. **One `ElementResolver` interface, three configurations** (`execution/runner.py`): `static` (literal selector),
   `dom_only` (Tier 1), `hybrid` (Tier 1 + Tier 2). The assertion engine is the same object in all three.

2. **Tier 1 is deterministic and ordered from cheapest to most inferential** (`grounding/grounder.py`):
   1. `exact`: the literal selector, if it matches exactly one element and that element is visible (or the step only reads it).
   2. `exact+reveal`: the literal element exists but is hidden behind a collapsed `<details>` or an inactive `role=tabpanel`. The
      grounder clicks the revealing control, as a user would. This is generic: it works on any disclosure or tab widget.
   3. `exact+wait`: the page declares itself busy (`aria-busy`, `role=progressbar`, `.spinner/.loading`). The grounder keeps polling
      up to `patience_ms` (15 s) instead of failing at the normal 5 s timeout, and it **never accepts a semantic match on a busy page**,
      because half-rendered pages are where wrong matches come from.
   4. `semantic` / `semantic+reveal`: one `page.evaluate` enumerates the DOM/accessibility candidates allowed for the action kind
      (click: buttons/links/tabs; fill: text inputs; select: combobox/listbox; read: short-text elements with an id, test id,
      `data-field` or ARIA label). Each candidate is scored against the target's role (head noun of the intent), accessible name,
      selector words and intent words (`grounding/scoring.py`).
      **Confidence = top score, scaled down linearly when the margin over the runner-up is under 0.15.** Two equally plausible
      elements therefore give confidence 0 and are never guessed between.

3. **Routing threshold τ = 0.5, chosen on clean pages only.** `benchmarks/grounding_calibration.py` runs the clean suite with the
   literal selector as ground truth and asks the scorer which element it *would* pick if the selector were gone. Result
   (`benchmarks/results/m3_shadow_calibration.json`): 180 decisions, 11 distinct targets, 0 wrong accepts at every τ from 0.30 to 0.55,
   and 19 decisions below τ. τ = 0.5 sits inside that zero-error plateau. No drift mutation was used to pick τ or the weights.

4. **Tier 2 (VLM) sees a closed set** (`grounding/tier2.py`). Below τ, the top-8 Tier-1 candidates are boxed and numbered on a
   screenshot (set-of-marks) and listed in text. The model (Claude, `claude-opus-5-5`, effort `low`, structured output
   `{found, index, reason}`) may return one of those numbers or `found=false`. Any other index is `rejected`. It cannot invent
   selectors or coordinates. Without credentials the provider reports `unavailable`. The step is then **unresolved → ERROR**, and the
   record carries `tier2="unavailable"`. Nothing is simulated or substituted.

5. **Healing changes only *where* a value is read, never *how* it is judged.**
   * UI text checks (`text_eq`, `text_contains`) are located through the same grounder (`purpose="assertion"`). The comparison is the
     unchanged strict string comparison, and `AssertionResult.healed` records the relocation.
   * `visible`/`hidden` checks are **never** healed: an absence must not be explained away by finding some other element.
   * The scorer never receives an assertion's `expected` value, so it cannot drift toward whichever element shows the "right" answer.
   * DB, API-status and invariant checks are not grounded at all. They stay authoritative for business correctness.

6. **API schema drift is healed by a learned contract, not by guessing** (`grounding/schema_heal.py`). On the clean system the
   runner records the key and JSON-type shape of every object a journey reads. A missing key may be remapped only to a key that
   (a) is new relative to that contract, (b) has the same JSON type, and (c) is the *only* such key. Ambiguity or unstable shapes stay
   inconclusive. The remapped value is compared strictly, so a renamed field carrying a wrong value still FAILS.

7. **Every decision is logged** as a `GroundingRecord` on its `StepResult`, or `final_grounding` for final checks. A record holds
   purpose, tier (1, 2 or unresolved), method, confidence, margin, candidate count, chosen element, Tier-2 status, total/Tier-1/Tier-2
   latency and token counts. `benchmarks/run_m3_eval.py` aggregates exact per-tier counts and latency percentiles from these records.

## Why the false-pass rate stays bounded

A false pass needs a run on a faulty system in which every *conclusive* check passes. Grounding can only influence UI text checks.
Every exposed fault in the catalog is also caught by DB rows, API values or invariants that grounding never touches (M2: 160/198
exposed fault runs FAILED on those checks, and the rest ERRORed). The worst that grounding can do is mislocate a UI text check, so the
bound is "UI-only evidence of a fault". The M3 evaluation measures the rate directly (see the M3 report) instead of relying on this
argument.

## Alternatives considered

| Option | Why not |
|---|---|
| Call the VLM on every step | ~100× more calls, adds model latency to every step, and the model would see pages where the exact selector is right |
| Let the VLM return coordinates to click | The output cannot be checked against the DOM, and pixel clicks are not repeatable. Set-of-marks keeps the choice auditable |
| Accept the best semantic match regardless of margin | The shadow calibration showed confident-looking wrong picks before FAIL-003 was fixed. The margin rule turns ties into "ask Tier 2" |
| Heal `hidden`/`visible` checks | Would turn "error message missing" into a pass whenever any element matches. Kept literal |
| Fuzzy JSON key matching (edit distance) | `tax_amt → gst_total` has no string similarity. Type + novelty + uniqueness is stricter and works here |

## Consequences

* (+) Drift healing is deterministic and replayable for every Tier-1 decision. Tier 2 runs only below τ and is fully logged.
* (+) The configuration under evaluation is explicit in every run record (`qa.resolver` span attribute, `config` in result rows).
* (−) Semantic scanning waits `settle_ms` (0.8 s) before trusting the DOM, so a healed step costs about 0.85 s more than an exact one.
* (−) Container targets (e.g. a whole `<table>` checked with `text_contains`) are not read candidates. They stay unhealed (conservative).
* (−) Without credentials, `hybrid` behaves exactly like `dom_only` except that it logs `tier2=unavailable`. Tier-2 accuracy is **not
  measured** in M3 (see the M3 report and the deferred log).

## M5 update (2026-12-15): Tier 2 measured with a local VLM

* **New backend:** `OllamaTier2` serves the same prompt, schema and closed-set validation from a local model (Qwen2.5-VL-3B Q4_K_M,
  CPU).
* **In the end-to-end suite** (`m5_eval_report.md`), Tier 2 was reached 51 times in 5,580 runs. All 51 were the same 2-candidate
  decision, and all were answered correctly. False passes stayed 0/297.
* **In shadow mode** (`m5_tier2_shadow.md`), the model was right on 15/52 clean-page decisions and wrong on 34/52. 37 of its 49 answers
  were candidate 0, so the suite's 51/51 is explained by position bias
  ([FAIL-005](../failures_and_postmortems/FAIL-005_vlm_heal_explained_by_position_bias.md)).
* **Consequences for this decision:**
  1. **The routing design holds.** Tier 2 is rare (0.47 % of decisions), closed-set, and outside the verdict path. Wrong picks therefore
     cost a failed run, never a false pass.
  2. **The hybrid configuration should not be enabled with this model.** A Tier-2 backend must first pass the shadow ablation
     (`benchmarks/tier2_shadow.py`). A permuted-numbering consistency gate is deferred.
  3. **Even on the 7 decisions Tier 1 would route below τ, Tier 1's own top guess (5/7) beat the VLM (0/7).** Abstaining stays the
     right default when no strong Tier 2 is available.
