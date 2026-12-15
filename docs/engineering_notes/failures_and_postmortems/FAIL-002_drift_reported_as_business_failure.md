# FAIL-002 · UI/schema drift was reported as a business-logic FAILURE

* **Milestone:** M2 · **Severity:** High (it would have poisoned RCA labels and the heal-rate denominator) · **Status:** Fixed, guarded by the baseline metrics
* **Found:** first smoke run of every mutation against `o2c-happy-001`, 2026-12-15

## Symptom

Under two behaviour-preserving drifts, the static baseline reported **FAILED** (meaning "the system computed something wrong")
when nothing about the business outcome had changed:

| Mutation | Reported | Failed assertions |
|---|---|---|
| `ui.order_render_delay` | FAILED | `draft_status_shown`, `confirmed_status_shown` |
| `api.billing_tax_field_renamed` | FAILED | `billing_api_tax_amt` |

The other UI drifts (renamed button, renamed input, moved button) correctly produced **ERROR**, because the *action's* element was
missing. The inconsistency came from *assertions*, not actions.

## Root cause

`AssertionEngine.evaluate` turned any exception raised while evaluating an assertion into `passed=False`. That is the right choice for
*safety*: it never becomes a pass. It is the wrong choice for *meaning*. Two different situations collapsed into one:

1. "I observed the value and it was wrong." This is a real FAILED.
2. "I could not observe the value": the element was not rendered within the timeout, or the JSON key was absent. This is inconclusive.

The render-delay case also made the result **timing-dependent**. The UI assertion timed out at 5 s, but the next step's `capture_text`
waited long enough for the element to appear at 6 s, so the journey limped on.

## Why it matters downstream

* **M3 heal rate:** drift that surfaces as FAILED looks like a detected bug. A healing agent would then be "penalised" for passing it,
  or be tempted to heal through a business-assertion failure, which is exactly the false-pass risk this project exists to bound.
* **M4 RCA labels:** a drift mislabelled as `logic_bug` at the QA layer would mislead the RCA classifier and its evaluation.

## Fix

* `AssertionResult.inconclusive: bool` was added. `InconclusiveAssertion` is raised when a UI target is not visible within the timeout or
  a JSON path is absent. It is **still `passed=False`**: never a pass.
* Step status: any conclusive failure gives FAILED. Only inconclusive failures give **ERROR**, and the journey aborts as it would for a
  missing element.
* Journey status: a conclusive business failure dominates (FAILED). Otherwise any step error or inconclusive check gives ERROR.

## Verification (measured, clean-commit baseline)

Every exposed run under the 5 breaking drifts is now ERROR and none are FAILED. Every exposed run under logic/data faults is non-pass
(0 false passes). See the [M2 report](../milestones/M2_mutations_and_datasets_report.md).

## Remaining caveat (documented, not fixed)

ERROR is still **not** drift-exclusive. When a real fault makes an *action* impossible, the run is also ERROR: for example an
`infra.fulfillment_event_500` 502 hits an API step that expects 200, or `data.inventory_missing_sku` removes a dropdown option. That is
correct at the QA layer ("could not execute"), but it means **ERROR ≠ ui_drift**. The M4 RCA agent must classify from traces, logs and
state, never from the QA verdict alone.

## Lesson

A verdict enum needs one value per *epistemic state*, not just per outcome. "Wrong" and "unknown" must stay distinct all the way into
the metrics.
