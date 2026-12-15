# FAIL-004 · A data fault that surfaced without an error was classified as a logic bug (or not at all)

* **Milestone:** M4 · **Severity:** Medium (right service, wrong category, so the triage would go to the wrong owner: a code fix instead of
  a master-data fix; no false pass) · **Status:** Fixed in agent v2; guarded by two unit tests; re-measured (`m4_rca_v2`)
* **Found:** the first full RCA evaluation (`benchmarks/results/m4_rca.md`, agent v1 @ `954fa1a`), 2026-12-15

## Symptom

Agent v1 classified 135 of 159 analysed runs correctly. The other 24 misses were all from one fault, `data.inventory_missing_sku`
(SKU-1002 deleted from the catalogue): 4 of 28 runs were right.

| Runs | What the run showed | v1 verdict |
|---|---|---|
| 21 | No error at all. The global invariant `stock_ledger_consistent` failed: the ledger no longer adds up once a catalogue row is gone. These journeys do not even use SKU-1002 (the exposure oracle predicted they would pass). | inventory / **logic_bug** |
| 3 | UI journeys: `select_option` on `#sku-select` timed out after 5 s (`TimeoutError: Locator.select_option ...`). The dropdown no longer offers SKU-1002. No span errors, no grounding failure. | **unknown** / unknown |

## Root cause

The reference-data probe (ADR-003 §3) already reported the deleted row (`db_diff:inventory.products[SKU-1002]:deleted`) on every one of
these runs. Agent v1 consulted it in only one place: a **4xx origin error** whose message or logs quoted the key. The design assumed
data faults always surface as a rejected request. Two other paths exist:

1. **The failed check is the only symptom.** A check over aggregate data (a ledger, a report) fails when a master row disappears; no
   request is ever rejected. v1 saw a conclusive failed check and called it a logic bug.
2. **The key appears only in the step's input.** Playwright's timeout message names the selector, not the option value it was waiting
   for. So no key token reached the probe matching, and the run had no evidence v1 recognised.

## Fix (agent v2, `src/erp_qa/rca/rca_agent.py`)

* `_step_input_refdata`: for a failed or errored step, the values that step supplied (UI `value`, string fields of an API body) are
  candidate keys. A master-data diff that mentions one of them produces a `data_fault` signal for the row's owner, citing the diff and
  the runner's step span.
* `_refdata_behind_checks`: a conclusive failed check on a service whose reference tables gained or lost **rows** is a `data_fault`
  of that service, citing the diff and the assertion. Only row-level diffs count: normal O2C flows change cells (stock on hand) but
  never add or remove master rows.
* Both are ordinary signals, so the consequence rule (×0.25 after an origin error) and the evidence validator apply unchanged.

## Verification

* Unit tests:
  * `test_failed_check_over_deleted_reference_row_is_a_data_fault`, which also checks that cell changes alone still give
    `logic_bug`;
  * `test_step_input_naming_deleted_master_row_is_a_data_fault`.
* The full evaluation was re-run at the fix commit (`m4_rca_v2`). Numbers are in the [M4 report](../milestones/M4_rca_agent_report.md).
  **The v2 numbers for this fault are no longer held-out:** the fix was written after seeing these runs. The M4 report keeps v1 as the
  pre-registered result and shows v2 next to it.

## Lesson

An evidence source wired to one rule is a blind spot for every other rule. When a probe answers a general question ("what changed in
the data?"), each kind of failure the agent sees should be allowed to ask it, not only the one it was built for.
