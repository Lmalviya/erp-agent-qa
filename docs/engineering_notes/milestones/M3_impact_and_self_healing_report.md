# M3 · Impact Analysis & Hybrid Self-Healing Report

* **Status:** Exit criteria met for Tier 1 and impact analysis. **Tier 2 (VLM) is implemented but was not measured:** no credentials
  were available in this environment (see §2.2 and §5).
* **Code:** grounder frozen at `f9f9d85`; held-out drift written afterwards in `cedcebc`; impact agent `9137ddb`
* **Results:** `benchmarks/results/m3_eval.{md,json}` (`cedcebc`), `m3_impact.{md,json}` (`9137ddb`),
  `m3_shadow_calibration.json` (`f9f9d85`). Every number below is copied from those files.

## 1. What was built

| Component | Path | Role |
|---|---|---|
| Candidate extraction | `src/erp_qa/grounding/dom.py` | One `page.evaluate`: DOM + accessibility candidates per action kind (role, label, ARIA name, context label, ids, visibility, revealer) |
| Tier-1 scoring | `src/erp_qa/grounding/scoring.py` | Role (head noun) / accessible name / identifier words / intent words; confidence scaled by the runner-up margin |
| Grounder | `src/erp_qa/grounding/grounder.py` | `exact` → `exact+reveal` → `exact+wait` (busy-page patience) → `semantic` → Tier 2 below τ. Logs a `GroundingRecord` per decision |
| Tier 2 | `src/erp_qa/grounding/tier2.py` | Claude set-of-marks chooser over the closed candidate set (structured output); `unavailable` without credentials |
| API drift healing | `src/erp_qa/grounding/schema_heal.py` | Learned last-known-good JSON contract; unique same-type new-key remap; strict comparison afterwards |
| Runner configs | `src/erp_qa/execution/runner.py`, `erp-qa run --config` | `static` / `dom_only` / `hybrid` share one `AssertionEngine` |
| Impact agent | `src/erp_qa/impact/` | Static route/call-graph/template map (AST), runtime coverage from clean traces, data-key coverage, OCEL DFG propagation, keyword/random baselines |
| Change manifests | `benchmarks/change_manifests.py` | Each mutation as a diff: AST hunks, template render diff, migration SQL. No journey information, no flag labels |
| Held-out drift | `mock_erp/mutations/registry.py` (`heldout=True`) | 4 behaviour-preserving UI drifts written **after** the grounder freeze |
| Evaluations | `benchmarks/grounding_calibration.py`, `run_m3_eval.py`, `run_impact_eval.py` | Shadow calibration, three-way drift/fault evaluation, impact ranking |

Design and rationale: [ADR-002](../decisions/ADR-002_hybrid_grounding_routing.md); trade-offs §8–11 in the
[matrix](../trade_offs/trade_off_matrix.md).

## 2. Exit-criteria evidence

### 2.1 Heals significantly above the static baseline, 0 % false passes on injected faults ✅

`python -m benchmarks.run_m3_eval`: 31 journeys; clean ×2; each of 19 mutations ×1 per configuration; τ = 0.5; 2,659 s wall clock.
API contracts were calibrated on one clean suite run (31/31 passed, 3 contracts learned). No mutation was left active after the final reset.

| Metric (exposed runs) | static | dom_only | hybrid |
|---|---|---|---|
| Clean pass | 62/62 | 62/62 | 62/62 |
| **Breaking known drift** (5 mutations) | **0/90** | **90/90** | 90/90 |
| Non-breaking known drift (2 mutations) | 39/39 | 39/39 | 39/39 |
| **Held-out drift** (4 mutations, written after freeze) | **0/67** | **50/67 (74.6 %, 95 % CI 63.1–83.5)** | 50/67 |
| Drift, unexposed journeys | 145/145 pass | 145/145 | 145/145 |
| **False pass, all exposed fault runs** | 0/99 | **0/99 (95 % CI 0.0–3.7 %)** | not run (by design, see below) |
| False pass, exposed logic bugs | 0/61 | **0/61 (95 % CI 0.0–5.9 %)** | not run |
| Exposed fault outcomes | 80 FAILED, 19 ERROR | 80 FAILED, 19 ERROR | — |

Paired comparison on the same (mutation, journey) pairs, exact McNemar:

| Comparison | Pairs | Healed only by config | Passed only by static | p |
|---|---|---|---|---|
| dom_only vs static, known drift | 129 | 90 | 0 | 1.6 × 10⁻²⁷ |
| dom_only vs static, held-out drift | 67 | 50 | 0 | 1.8 × 10⁻¹⁵ |

How each drift was healed (exposed runs, dom_only):

| Mutation | Method | Result |
|---|---|---|
| `ui.create_button_renamed` | semantic (`#submit-order-btn` "Place Sales Order" beats the "New Sales Order" nav link on role) | 17/17 |
| `ui.qty_field_renamed` | semantic (label "Order quantity", role spinbutton) | 17/17 |
| `ui.confirm_moved_to_tab` | exact+reveal (opens the `<details>` summary) | 16/16 |
| `ui.order_render_delay` | exact+wait (`aria-busy` loading indicator → patience) | 18/18 |
| `api.billing_tax_field_renamed` | field_remap `tax_amt → gst_total` | 22/22 |
| held-out `ui.confirm_icon_button` | semantic (`aria-label` "Approve order") | 16/16 |
| held-out `ui.status_badge_restyled` | semantic (no id; row context label "Status", test id `status-pill`) | 17/17 |
| held-out `ui.form_split_into_tabs` | exact+reveal (clicks the `role=tab` that controls the hidden panel) | 17/17 |
| held-out `ui.customer_select_relabelled` | **unresolved**: "Sold-to party" / `#client-picker` vs "Product" / `#sku-select` score a tie (confidence 0.00) → routed to Tier 2 → `disabled`/`unavailable` → ERROR | **0/17** |

**Why the false-pass rate held:** no fault run contained a single healed assertion (0 runs). Under faults the UI is unchanged, so
every grounding decision was `exact`. The business checks that caught the faults (DB rows, API values, invariants) are never
grounded. Collateral non-passes on *unexposed* fault runs are identical for static and dom_only (21/149), so healing changed nothing
there either.

**Hybrid was run on clean + drift only** (`--hybrid-scope drift`). Without Tier 2 it is identical to dom_only by construction, and
the only extra information it produces is routing logs, which occur on drift.

### 2.2 Threshold routing logs exact Tier-1 vs Tier-2 counts and step latencies ✅ (Tier-2 execution ❌ not measured)

From the `GroundingRecord`s of every run (`m3_eval.md`, "Routing and latency"):

| | dom_only | hybrid |
|---|---|---|
| Grounding decisions | 3,632 | 2,219 |
| Tier 1 | 3,615 (exact 3,441 · semantic 84 · exact+reveal 33 · exact+wait 35 · field_remap 22) | 2,202 |
| Routed below τ | 17 (all `ui.customer_select_relabelled`) | 17 |
| Tier-2 status of those | `disabled` 17 | **`unavailable` 17**: no credentials |
| Tier-2 calls executed / tokens | 0 / 0 | 0 / 0 |
| Exact decision latency p50 | 4.6 ms | 4.9 ms |
| Semantic decision latency p50 / p95 | 845 / 888 ms | 855 / 891 ms |
| Step latency p50 / p95 (all runs) | 53 / 265 ms | 60 / 295 ms |
| Journey duration p50 (clean) | 607 ms (static: 710 ms) | 749 ms |

The semantic latency is dominated by the fixed 800 ms `settle_ms`, during which the grounder waits before trusting a DOM where the
literal selector is missing (deferred item). The clean-run step latency of dom_only is *not* worse than static. Its exact path uses an
immediate `count()` instead of `wait_for(attached)`, and the differences are within run-to-run noise.

**What is not proven:** Tier-2 accuracy, latency and cost. The 17 routed decisions are exactly the cases where a VLM is needed
("Sold-to party" means customer, but no DOM signal says so). The provider, its closed-set validation and its availability check are
unit-tested. It has **never been called** in this environment, and no Tier-2 number is reported anywhere.

### 2.3 Impact analysis beats random and keyword selection on Recall@K and skipped-test ratio ✅

`python -m benchmarks.run_impact_eval`: one clean coverage run (31/31 passed); 19 change manifests derived mechanically from source.
Ground truth is `harness.exposed`. Recall/Precision@K are **exact expectations under random tie-breaking**, so an arbitrary order
among equal scores earns nothing. Random uses 1,000 seeds.

| Mean over 19 changes | impact | impact (no OCEL) | keyword | random | oracle ceiling |
|---|---|---|---|---|---|
| Recall@5 | **0.380** | 0.376 | 0.295 | 0.160 | 0.407 |
| Recall@10 | **0.631** | 0.623 | 0.534 | 0.323 | 0.664 |
| Precision@5 | **0.948** | 0.930 | 0.814 | 0.495 | — |
| Precision@10 | **0.885** | 0.867 | 0.788 | 0.500 | — |
| Selection recall (selected ∩ exposed / exposed) | **1.0** (19/19 changes) | 1.0 | 1.0 | 0.683 at the same size | — |
| **Skipped-test ratio** | **0.317** | 0.317 | 0.026 | (0.317 → recall 0.683) | — |

*Oracle ceiling* = mean of min(K, |exposed|)/|exposed|: many changes expose more than 5 journeys, so Recall@5 cannot reach 1.
Impact reaches 93 % (R@5) and 95 % (R@10) of that ceiling.

Per-change highlights (`m3_impact.md`):
* `logic.billing_wrong_gst_rate`: R@10 = 1.0. The constant `"GST"` on the changed line matches the tax name reached from the journey's
  customer → region → tax-rate row.
* `data.billing_missing_tax_rate` / `data.crm_invalid_tax_region`: R@5 = 1.0 via referenced keys (`C004 → DE`, `C002`).
* Weak spot: the CRM data change (`data.crm_invalid_tax_region`) selects **all 31** journeys (skipped 0) for 4 exposed ones, because
  every journey touches CRM and a service touch is a weak (0.1) link. The link never helped recall in this suite. Removing it is a post-hoc idea and is logged, not applied.
* OCEL process propagation is a **marginal** gain (R@5 0.380 vs 0.376). The route→activity mapping onto the reference log is an
  assumption, and runtime traces already capture most reachability.

### 2.4 M3 engineering notes ✅

[ADR-002](../decisions/ADR-002_hybrid_grounding_routing.md) · [FAIL-003](../failures_and_postmortems/FAIL-003_value_text_used_as_element_name.md) ·
trade-offs §8–11 · deferred log (M3 rows) · overview §8–9 · this report.

## 3. Overfitting guards (why the drift numbers are not fitted)

1. **Threshold and weights chosen on clean pages only.** The shadow calibration uses the literal selector as truth: 180 decisions,
   11 distinct targets, 0 wrong accepts for τ ∈ [0.30, 0.55], so τ = 0.5. Unique-target top-1 accuracy is 10/11. The miss is
   `#orders-table`, a container, which is not a candidate by design.
2. **Freeze before held-out.** `f9f9d85` froze the grounder. The four held-out mutations and their ground truth were written afterwards
   (`cedcebc`, verifiable in history), and the grounder was not changed after seeing their results.
3. **Held-out results are reported separately**, including the failure (17/17 ERROR on the relabelled customer dropdown).

## 4. Issues hit

* **FAIL-003:** value text used as an element's name, plus role inferred from a prepositional modifier. The calibration caught it before
  the freeze (17 wrong accepts at τ = 0.5 → 0).
* The render-delay heal was first logged as a plain `exact` match, which would have undercounted heals. It now logs `exact+wait`
  (healed) whenever the match only appeared after the normal timeout.
* A CLI edit made during the evaluation would have stamped the results `-dirty`. It was parked until the run finished, so
  `m3_eval` carries the exact revision `cedcebc`.

## 5. Not done / deferred (logged in [04_deferred](../04_deferred_and_future_work.md))

* **Tier-2 measurement:** needs credentials (`ant auth login`, or `ANTHROPIC_API_KEY` on the cloud environment). The ScreenSpot-Pro
  adapter from M2 is the planned external benchmark for it.
* Container read targets, fixed `settle_ms`, line-level coverage, OCEL export of sandbox runs.

## 6. Next: Milestone 4

RCA agent (`otel_client.py`, `rca_agent.py`): localise the root service and classify ui_drift / logic_bug / data_fault / infra_error
with span/log evidence, on the mock ERP faults and RCAEval RE1-OB/RE3-OB, against a naive raw-log LLM baseline. The M3 grounding
records give RCA a strong ui_drift signal. The LLM-based parts of M4 hit the same credential constraint as Tier 2.
