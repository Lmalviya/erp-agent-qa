# FAIL-003 · The semantic grounder used an element's *value* as its *name* and confidently picked the wrong element

* **Milestone:** M3 · **Severity:** High (a confident wrong heal on a read target is the path to a false pass) · **Status:** Fixed before
  the grounder freeze; guarded by a unit test and by the clean-page shadow calibration
* **Found:** first run of `benchmarks/grounding_calibration.py` (clean system, literal selector as ground truth), 2026-12-15

## Symptom

The shadow calibration asks the Tier-1 scorer which element it would pick if the literal selector disappeared, on pages where the
selector is still correct. On the first run:

| Target | Scorer's pick | Confidence | Verdict |
|---|---|---|---|
| `#order-id` "Order number in heading" (capture) | `<h1 id="page-title">Sales Order 1</h1>` | **0.51**, above τ = 0.5 | **wrong** |
| `#customer-select` "Customer dropdown" | correct element | 0.43, margin 0.12 | right, but unconfident |

So 17 of 180 decisions would have been accepted **wrongly** at τ = 0.5, and the correct customer dropdown would have been routed away
from Tier 1.

## Root cause

Two generic scoring mistakes:

1. **Value text counted as name text.** The scorer added `innerText` to every candidate's accessible-name tokens. For a button,
   visible text *is* the name ("Create Order"). For a read target or a form control, it is the *current value*: the heading's text
   "Sales Order 1", or a `<select>`'s full option list. The heading's text supplied the word "order", while the
   `<span id="order-id">1</span>` it contains had no name words at all (digits are dropped), so the heading won. The customer
   `<select>`'s "name" was its whole option list (every customer name and region), which diluted the match with its label "Customer".
2. **Role inferred from a modifier.** The target role was taken from *any* role word in the intent, so "Order number **in heading**"
   wanted role `heading`. That pushed the scorer toward the `<h1>`.

## Fix

* Visible text is used as name evidence **only for clickables** (`kind == "click"`). For fill/select/read candidates the name comes
  from `<label>`, `aria-label`/`aria-labelledby`, placeholder, title and the row/definition context label.
* The role is inferred only from the **head noun** of the intent: the last word before a prepositional modifier
  ("in / on / of / from / under / inside / within / next to / near").

After the fix: 0 wrong accepts at every τ in 0.30–0.55. The 19 decisions below τ (`#order-id`, `#orders-table`) go to Tier 2 or stay
unresolved, which is the conservative outcome.

## Why this was caught before any drift result

The calibration uses only clean pages, so the fix is not tuned to any drift mutation. The grounder was frozen (commit `f9f9d85`)
after this fix and *before* the held-out drift mutations were written.

## Regression guards

* `tests/unit/test_grounding.py::test_value_text_is_not_a_name_for_read_targets`
* `tests/unit/test_grounding.py::test_role_from_head_noun_only`
* `benchmarks/results/m3_shadow_calibration.json`: rerun on any scorer change. `accepted_wrong` must stay 0 at the chosen τ.
