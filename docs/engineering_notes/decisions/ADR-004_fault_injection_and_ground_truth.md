# ADR-004 · Fault injection design and evaluation ground truth

* **Status:** Accepted (Milestone 2, 2026-12-15)
* **Related:** [ADR-001](ADR-001_mock_erp_and_state_reset.md), [FAIL-002](../failures_and_postmortems/FAIL-002_drift_reported_as_business_failure.md), [M2 report](../milestones/M2_mutations_and_datasets_report.md)

## Context

M3–M5 metrics (heal rate, false-pass rate, RCA top-k, fault-type accuracy) are only meaningful if every injected fault has
unambiguous ground truth: where the defect lives, what category it is, whether business behaviour changed, and *which journeys it
should affect*. Injection must also be reversible in milliseconds so that around 1,000 runs per benchmark stay independent.

## Decisions

1. **Two injection mechanisms, one registry** (`mock_erp/mutations/registry.py`):
   * **Code flags:** in-process switches checked at named hook points (`ctx.faults.active("...")`). They model code regressions
     (wrong rate, truncation, dropped field, skipped decrement, crashing consumer) and UI/API drift (templates and response views).
   * **Data mutations:** registered `apply_sql`/`revert_sql` pairs. Only registered SQL ever runs, never arbitrary SQL through the
     admin API.
2. **Reset dominates.** `/admin/reset` on every service clears all flags *and* restores the DB snapshot, so a forgotten `revert` cannot
   leak into the next run. This is verified by an e2e test that applies all 15 mutations and then compares full DB dumps against the
   baseline.
3. **Mutations are routed to their `root_service`.** Applying a billing mutation on CRM is rejected with 400, so the registry's
   `root_service` *is* the localisation ground truth.
4. **Ground truth lives in `benchmarks/`, never in `erp_qa/`.** The agent under test cannot read the catalog. `benchmarks/harness.py`
   defines `exposed(mutation, journey)` from journey facts (customer, lines, which surfaces it touches), the seed fixture and the
   independent tax oracle. It is *not* derived from observed outcomes, which would be circular.
5. **`behavior_preserving` decides what "correct" means:**
   * preserving drift + exposed journey → a correct agent **passes** (heals). Static-baseline non-passes are its brittleness.
   * real fault + exposed journey → a correct agent **does not pass**. A pass is a **false pass**.
   * Non-breaking drifts (`ui.optional_po_field_added`, `api.billing_currency_field_added`) are included on purpose: an agent that
     "heals" by loosening checks would show up as collateral failures or passes elsewhere, and these two must keep passing.
6. **Root cause ≠ error surface, on purpose.** `data.crm_invalid_tax_region` lives in CRM master data, but the error surfaces in billing
   (422). `logic.crm_drops_customer_email` lives in CRM but corrupts fulfillment state. These cases are what separate real RCA from
   "blame the first ERROR span".
7. **Schema-drift contract:** for `api.billing_tax_field_renamed`, the internal consumer (CRM) ships in lockstep (a tolerant reader), so
   only the *test contract* drifts. Without this choice the rename would be a production outage, not drift.

## Consequences

* (+) Every catalog entry is exposed by at least one golden journey (unit-tested), so no fault is silently untestable.
* (+) The baseline is exactly deterministic across repeats for all 16 states (clean plus 15 mutations).
* (−) `exposed()` is hand-written per mutation. A new mutation without a rule raises `KeyError`, which fails loudly rather than
  silently counting it as unexposed.
* (−) Whole-state invariants (`stock_ledger_consistent` over all SKUs) also detect catalogue faults in journeys that never use the SKU.
  These are reported separately as *collateral non-pass* rather than folded into detection.
