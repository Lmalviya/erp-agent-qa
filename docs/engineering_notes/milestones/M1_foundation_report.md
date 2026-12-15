# M1 · Foundation Report: Contracts, Mock O2C ERP & Telemetry

* **Status:** ✅ All four exit criteria met and verified with runnable commands (2026-12-15)
* **Decisions:** [ADR-001](../decisions/ADR-001_mock_erp_and_state_reset.md) · **Failures:** [FAIL-001](../failures_and_postmortems/FAIL-001_duplicate_server_spans.md) · **Architecture:** [00 overview](../00_system_overview_and_architecture.md)

## 1. What was built

* **Contracts** (`src/erp_qa/core/schemas.py`): `ElementTarget` (the selector plus semantic hints `intent`/`role`/`name`/`text` for the M3
  grounder), `UIAction`/`APIAction` (a discriminated union), `DBAssertion` (read-only SQL is enforced), `APIAssertion`, `UIAssertion`,
  `InvariantAssertion`, `Journey`, `StepResult`, `JourneyRunResult`, `TelemetrySpan`, `RCAVerdict` and `EvidencePointer`. All models use
  `extra="forbid"`. `RCAVerdict` rejects a classified verdict without evidence, and `validate_evidence()` returns span ids that do not exist
  (the hook for M4's "no hallucinated span IDs" criterion).
* **Mock O2C ERP** (`mock_erp/`): CRM/Order, Inventory/Warehouse, Billing/Tax and Fulfillment/Notification. Each has its own SQLite file, a
  baseline snapshot and `/admin/reset`. There is a server-rendered operator console, an orchestrated confirm saga with compensation,
  JSONL logs carrying trace and QA ids, and a local OTLP collector with a run-indexed span query API.
* **Deterministic execution and verification** (`src/erp_qa/`): a Playwright executor bound to literal selectors (the future static
  baseline), an assertion engine that opens service DBs read-only, an independent Decimal tax oracle, and four business invariants
  (`tax_matches_rate_table`, `order_invoice_totals_consistent`, `stock_ledger_consistent`, `o2c_saga_complete`). Also a trace checker
  and the `erp-qa` CLI.
* **Golden journey** `o2c-happy-001`: 7 steps and 18 assertions (UI, DB, API, invariants). Expected values were derived by hand from seed
  data: 3 × 12.50 = 37.50 subtotal, 18% GST = 6.75, total 44.25, stock 100 → 97.

## 2. Exit-criteria evidence

Environment: Linux container, Python 3.13.18, FastAPI 0.168.1, Starlette 1.7.0, OpenTelemetry SDK 1.46.1, Playwright 1.66.0
driving Chromium build 1243 (headless). All numbers below come from `var/reports/m1_gate.json`, produced by
`python -m erp_qa.cli gate m1 --runs 5` on the final code. That file is generated, not committed: re-run the command to reproduce it.

| Criterion | Command | Result |
|---|---|---|
| One command starts the 4 services + UI + OTel exporter/collector | `python -m mock_erp up` | 6 processes healthy (collector, inventory, billing, fulfillment, crm, ui). Ctrl-C/SIGINT shuts all of them down; the e2e fixture checks this and the test ports are freed |
| Happy path passes 100% deterministically, 5 consecutive runs, with a reset between runs | `erp-qa gate m1 --runs 5` | **5/5 PASSED**. The state fingerprint (captured vars + every final-assertion actual) is **identical across all 5 runs** |
| End-to-end trace with correlated parent-child spans UI→CRM→Inventory/Billing/Fulfillment | same, plus `--tree` | **5/5 traces pass**: 1 trace per run, 1 root, 0 orphans, 0 duplicates, every CLIENT span has exactly 1 SERVER child, every non-root span carries `qa.run_id` and `qa.step_id`. **37 spans per run** in all 5 runs. Edges: `qa-runner→ui`, `ui→crm`, `ui→inventory`, `crm→inventory`, `crm→billing`, `crm→fulfillment` (plus `qa-runner→crm/billing` from API assertions) |
| Engineering notes | this file, ADR-001, FAIL-001, trade-off matrix, catalog, deferred | Done |

Test suite: `python -m pytest tests -q` → **21 passed** (16 unit, 5 e2e; the e2e suite boots its own isolated stack on ports 18100–18104/14318).

### Measured timings (5 runs; for context only, not a benchmark)

| | median | min | max |
|---|---|---|---|
| Journey wall time (incl. browser launch) | 1429.9 ms | 1417.6 ms | 1501.5 ms |
| Client-side reset of 4 services (HTTP) | 76.3 ms | — | 94.7 ms |
| Server-side DB restore per service (single sample after the gate) | — | 1.5 ms | 2.1 ms |

| Step | median ms | min | max |
|---|---|---|---|
| `open_new_order` | 101.5 | 87.4 | 123.2 |
| `select_customer` | 19.3 | 17.4 | 21.9 |
| `select_product` | 14.2 | 13.6 | 18.6 |
| `enter_quantity` | 16.3 | 14.7 | 17.8 |
| `create_order` | 181.7 | 165.9 | 188.2 |
| `capture_order_id` | 10.6 | 9.2 | 13.6 |
| `confirm_order` (5-service saga) | 230.4 | 220.3 | 249.4 |

These include synchronous span export (ADR-001 §7). Use them only for comparisons within this same setup.

## 3. Proving the gate is not vacuous

A deterministic pass means nothing unless the same assertions fail on bad state. Three negative controls live in `tests/e2e/test_m1_gate.py`:

1. **Reset is load-bearing.** A second run *without* reset is `FAILED`, specifically on `deterministic_ids_after_reset` and
   `inventory_stock_decremented`.
2. **Corrupted tax is caught.** After a passing run, billing's `tax_amt_cents` and `total_cents` were bumped by 1 directly in SQLite.
   `billing_invoice`, `billing_api_tax_amt`, `inv_tax_oracle` and `inv_totals` all fail.
3. **The tax oracle is independent.** The service's integer half-up arithmetic was compared against the test-side Decimal `ROUND_HALF_UP`
   oracle for every subtotal from 0 to 20,000 minor units at every seeded rate (0, 725, 1800, 1900 bps). They agree on
   every value.

The trace checker has its own unit tests for an orphan span, a duplicate SERVER span (FAIL-001 regression) and a missing service hop.

## 4. Issues hit

* **FAIL-001:** duplicate SERVER spans from FastAPI's native telemetry, and the first trace gate did not detect them. Fixed. The gate now
  checks for the absence of extra structure as well as the presence of the required structure.
* Stray root spans from `/admin/reset`. Fixed by excluding `/admin/*` from tracing.
* A Playwright and Chromium build mismatch in the container. Handled by a launcher fallback (see the failure catalog).

## 5. Known limitations carried into M2

* Every M1 UI journey binds to `id` selectors only. The console deliberately also exposes `data-testid`, ARIA labels and visible text so
  that M2 drift can break ids while leaving the semantic signals the M3 Tier-1 grounder will need.
* `UIAssertion` resolves its target only with the static selector. In M3, DB and API assertions remain authoritative for business state,
  and whether UI assertions may use grounded locators must be decided explicitly in ADR-002 (bounding the false-pass risk).
* `billing` exposes `tax_amt`, and CRM consumes it. A `tax_amt → gst_total` drift in M2 will therefore break both the inter-service
  contract and API assertions. That is intended: it is a realistic schema-drift blast radius for impact analysis.

## 6. Next: Milestone 2

Reversible fault injectors (UI/schema drift, logic bugs, data faults), dataset adapters (OCEL 2.0, ScreenSpot-Pro/WebUI, RCAEval), 30+
golden journeys, and measured static-baseline pass rates on clean and mutated ERP states.
