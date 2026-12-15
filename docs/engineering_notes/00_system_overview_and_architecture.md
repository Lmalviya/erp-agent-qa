# 00 · System Overview & Architecture

*Living document. Last updated: end of Milestone 5 (2026-12-15).*

## 1. Purpose and the one hard rule

erp-agent-qa covers **test lifecycle automation** for a multi-service ERP: selecting the journeys a change affects, executing
UI/API journeys that heal under UI and schema drift, verifying business state deterministically, and localising root causes
from traces and logs.

**Hard rule:** LLM/VLM components may help with *grounding* (how to interact), *ranking* (which journeys) and *triage* (where to
look). **Only deterministic code produces an `AssertionResult`.** The type system enforces this layering: `AssertionResult` is
built only inside `erp_qa.verification.assertions.AssertionEngine`.

## 2. Components (status at end of M5)

| Layer | Module | Status | Contract |
|---|---|---|---|
| Contracts | `erp_qa.core.schemas` | ✅ M1 | `Journey`, `Step`, `UIAction`/`APIAction`, `DB/API/UI/InvariantAssertion`, `JourneyRunResult`, `TelemetrySpan`, `RCAVerdict` |
| SUT discovery | `erp_qa.core.sandbox` | ✅ M1 | Reads `var/sandbox.json`; erp_qa never imports `mock_erp` |
| Executor (static) | `erp_qa.execution.journey_executor` | ✅ M1 | `JourneyExecutor.run(journey) -> JourneyRunResult`; pluggable `ElementResolver` |
| Assertions | `erp_qa.verification.assertions` | ✅ M1 | Read-only SQLite, HTTP JSON paths, UI text, named invariants |
| Trace check | `erp_qa.telemetry.trace_check` | ✅ M1 | `check_run_trace(collector, run_id) -> TraceCheckResult` |
| Mock ERP | `mock_erp.services.*`, `mock_erp.ui` | ✅ M1 | REST + HTML, SQLite per service, `/admin/reset` |
| Collector | `mock_erp.collector` | ✅ M1 | OTLP/HTTP protobuf in; `/api/spans?run_id=`, `/api/traces/{id}` out |
| Fault injectors | `mock_erp.mutations`, `mock_erp.common.faults` | ✅ M2 (+4 held-out drift in M3) | 19 mutations; `POST/DELETE /admin/mutations/{id}` on the root service; `/admin/reset` clears all |
| Dataset adapters | `benchmarks.datasets.{ocel,screenspot_pro,rcaeval,fetch}` | ✅ M2 | OCEL 2.0 JSON → `OcelLog` (+ object-centric DFG); ScreenSpot-Pro → `GroundingSample`; RCAEval zip → `RCACase`/`RCASpan`/`RCALog` |
| Golden suite | `journeys/golden/` (+ `generate_golden.py`) | ✅ M2 | 31 journeys: 15 UI, 13 API, 1 mixed, 2 UI read/draft |
| Eval harness + baseline | `benchmarks.harness`, `benchmarks.run_baseline` | ✅ M2 | Exposure ground truth per (mutation, journey); results in `benchmarks/results/` |
| Grounder (Tier 1 DOM/AX, Tier 2 VLM) | `erp_qa.grounding.{grounder,scoring,dom,tier2}` | ✅ M3; Tier 2 measured in M5 with a local VLM (`OllamaTier2`); the Claude backend is still unmeasured | `HybridGrounder` is an `ElementResolver`; emits `GroundingRecord`s |
| API drift healing | `erp_qa.grounding.schema_heal` | ✅ M3 | `ContractStore.lookup(service, url, json_path, body) -> (value, healed)` |
| Runner configs | `erp_qa.execution.runner`, `erp-qa run --config` | ✅ M3 | `static` / `dom_only` / `hybrid` |
| Impact agent | `erp_qa.impact.{impact_agent,static_map,coverage,process_graph,manifest}` | ✅ M3 | `ImpactAgent.rank(ChangeManifest) -> [Impact]`; `select()` = non-zero score |
| RCA trace index | `erp_qa.telemetry.otel_client` | ✅ M4 | `OtelClient.index(run_id) -> TraceIndex` (spans + JSONL logs joined by span id; `log:<svc>:<line>` refs; origin error spans) |
| RCA agent | `erp_qa.rca.{rca_agent,refdata,evidence}` | ✅ M4 | `RCAAgent.analyse(result, index, journey) -> (RCAVerdict, RCAContext)`; `invalid_evidence(verdict, ctx)` resolves every pointer |
| RCA baselines | `erp_qa.rca.{baselines,llm}` | ✅ M4 (raw-log LLM run on a local 7B model; Claude variant not run) | first error span / most error logs / assertion owner; raw-log LLM via structured output |
| RCAEval localisers | `erp_qa.rca.localise` | ✅ M4 | trace (callee-attributed), log (template novelty), metric (robust z); tie-aware AC@k |
| End-to-end benchmark | `benchmarks/run_eval.py`, `report.py`, `tier2_shadow.py` | ✅ M5 | `run_eval` → `results/m5_eval.json` (every run, resumable) → `report` → `m5_eval_report.{md,json}`; Tier-2 shadow ablation → `m5_tier2_shadow.{md,json}` |

## 3. Mock O2C ERP topology

Each service is a separate process with its own SQLite file (database-per-service).

| Service | Port | Owns | Key endpoints |
|---|---|---|---|
| UI console | 8100 | — (stateless) | `GET /orders/new`, `POST /orders`, `GET /orders/{id}`, `POST /orders/{id}/confirm` |
| CRM / Order | 8101 | customers, orders, order_lines | `POST /orders`, `POST /orders/{id}/confirm` (saga orchestrator) |
| Inventory / Warehouse | 8102 | products, reservations | `GET /products/{sku}`, `POST /reservations`, `POST /reservations/{id}/release` |
| Billing / Tax | 8103 | tax_rates, invoices | `POST /invoices` (response field `tax_amt`), `GET /invoices?order_id=` |
| Fulfillment / Notification | 8104 | shipments, notifications | `POST /shipments` (emits the `order_confirmed` event as PRODUCER/CONSUMER spans) |
| Local collector | 4318 | traces.sqlite3 | `POST /v1/traces` (OTLP), `GET /api/spans` |

**Confirm saga:** CRM → Inventory (reserve, decrement stock) → Billing (tax plus invoice) → Fulfillment (shipment plus notification). If
a downstream step fails, CRM releases the reservation and marks the order `FAILED` with `failure_reason = "<service>:<status>:<detail>"`.
That failure is visible in DB state, in spans (`ERROR` status) and in JSONL logs. M4 will rely on all three.

Money is stored as integer minor units, and tax rates as integer basis points, so every computation is exact.

## 4. Trace and correlation flow

1. The runner opens a root span `qa.journey <id>` and one child span `qa.step <step_id>` per step.
2. For each step it injects W3C `traceparent` (the step span) and `baggage` (`qa.journey_id`, `qa.run_id`, `qa.step_id`). It uses
   Playwright `set_extra_http_headers` for browser traffic and plain headers for API actions and API assertions.
3. Every service's HTTP middleware extracts the context and opens a SERVER span. Outbound calls go through
   `traced_request`, which opens a CLIENT span and injects the context.
4. `QABaggageSpanProcessor` copies the `qa.*` baggage onto **every** span, so the collector can index spans by run.
5. The JSONL logs (`var/logs/<svc>.jsonl`) carry `trace_id`, `span_id` and `qa.*`, so logs join to spans.

Example tree (real output of `erp-qa gate m1 --tree`, abridged):

```
[qa-runner] qa.journey o2c-happy-001
  [qa-runner] qa.step confirm_order
    [ui] POST /orders/{order_id}/confirm
      [ui] POST crm/orders/1/confirm                  (CLIENT)
        [crm] POST /orders/{order_id}/confirm         (SERVER)
          [crm] POST inventory/reservations  -> [inventory] POST /reservations
          [crm] POST billing/invoices        -> [billing] POST /invoices
          [crm] POST fulfillment/shipments   -> [fulfillment] POST /shipments
                                                  -> event.publish order_confirmed -> event.consume order_confirmed
```

## 5. Fault injection (M2)

```
benchmarks harness ──reset──► every service /admin/reset   (restore DB snapshot + clear flags)
        └──apply(id)──► root_service /admin/mutations/{id}  ─► code flag (hook point)  or  registered apply_sql
```

Hook points: UI templates (`fault("ui.*")`), billing tax computation and invoice view, CRM shipment payload, inventory decrement and
the fulfillment event consumer. Ground truth (`root_service`, `rca_label`, `behavior_preserving`, `exposed()`) is visible only to
`benchmarks/`. See [ADR-004](decisions/ADR-004_fault_injection_and_ground_truth.md).

## 6. Outcome semantics (needed for false-pass accounting)

* `ERROR`: the journey could not be **executed** (an element was not found, a timeout, an unexpected HTTP status). The remaining steps are
  `SKIPPED` and the final assertions are not evaluated. UI drift against the static baseline produces this.
* `FAILED`: the journey executed and a deterministic assertion was **conclusively** false. A conclusive failure dominates
  every other outcome.
* **Inconclusive** checks (the UI target was not visible, or the JSON key was absent) are `passed=False, inconclusive=True` and make the run
  `ERROR`, not `FAILED` (see FAIL-002). ERROR is *not* drift-exclusive: a real fault that blocks an action (a 502, or a missing option)
  is also ERROR.
* `PASSED`: every step executed and every assertion held.

A **false pass** (from M3 on) is a run that reports `PASSED` while a logic or data fault is injected.

## 7. Self-healing and impact analysis (M3)

```
journey step ──► HybridGrounder.resolve(target, kind)
                   1 exact selector (visible)                     ──► act
                   2 exact but hidden → click revealer (details/tab)
                   3 page busy (aria-busy/progressbar) → wait, never guess
                   4 DOM+a11y candidates → score(role, name, ids, intent) → conf ≥ τ ──► act
                   5 conf < τ → Tier 2 VLM picks one of the numbered candidates, or none
                   6 nothing → ERROR (unresolved), GroundingRecord(tier=None)
AssertionEngine (unchanged comparisons) ◄── may *locate* UI text / remap JSON key; never judges
```

* Grounding never sees expected values. `visible`/`hidden` checks are never healed. DB/API-status/invariant checks are never grounded.
* The impact agent maps a `ChangeManifest` (code hunks, template diff, migration rows) onto journeys. Signals: static call graph ∩
  runtime routes from clean traces, changed element ids ∩ selectors, changed row keys ∩ referenced keys, plus OCEL DFG propagation.

## 8. Root-cause analysis (M4)

```
failed run ──► OtelClient.index(run_id): spans (collector) + log lines (JSONL, same span ids)
               ReferenceDataProbe.diffs(): master rows vs. baseline snapshot (read-only)
RCAAgent signals (service, weight, category, evidence):
   origin error span 5xx/exception ─► infra_error @ that service             (3)
   origin error span 4xx           ─► data_fault  @ rejecting service        (3)
        + master row deleted/changed to the key in the error ─► its owner    (4)
   failing step input names a changed master row ─► data_fault @ owner       (4)
   "missing/unknown input" warning in a 2xx request ─► logic_bug @ caller    (2.5)
   conclusive failed check ─► logic_bug @ data owner (1); data_fault if owner lost/gained master rows (4)
   inconclusive check / unresolved grounding ─► ui_drift @ contract owner    (2)
   checks after an unexpected origin error count x0.25 (consequences)
verdict = services ranked by summed weight; category = strongest evidence kind (infra > data > logic > drift)
every pointer re-resolved by erp_qa.rca.evidence (span id + trace id, log line + quote, assertion, diff, grounding)
```

* RCA runs only on non-passing runs, after the run and before the next reset. It never changes a verdict (rule 2): it explains one.
* On RCAEval the same surface-vs-root idea becomes callee attribution of client error spans (`erp_qa.rca.localise`).

## 9. End-to-end benchmark (M5)

```
for seed in seeds:                      (seed = run order + impact random baseline; the SUT is deterministic)
    impact evaluation (clean coverage run → rank journeys per change manifest)
    for config in shuffle(static, dom_only, hybrid_rca):
        for (state, journey) in shuffle(clean + 19 faults × 31 journeys):
            reset → inject → run → record status, steps, grounding (tier, tokens, latency)
            hybrid_rca and not passed → trace index + probe → RCAAgent + baselines → pointers re-resolved
report: per seed → across seeds (mean [min–max]) → pooled (k/n, Wilson); paired McNemar; stability
tier2_shadow: VLM chooses on every clean-suite decision; literal selector = truth (FAIL-005)
```

## 10. Decision index

| ADR | Title | Status |
|---|---|---|
| [ADR-001](decisions/ADR-001_mock_erp_and_state_reset.md) | Mock ERP topology, telemetry wiring and state reset | Accepted (M1) |
| [ADR-002](decisions/ADR-002_hybrid_grounding_routing.md) | Hybrid grounding: routing, healing scope, false-pass bounding | Accepted (M3) |
| [ADR-003](decisions/ADR-003_rca_trace_indexing.md) | RCA trace indexing, evidence-first verdicts and the reference-data probe | Accepted (M4) |
| [ADR-004](decisions/ADR-004_fault_injection_and_ground_truth.md) | Fault injection design and evaluation ground truth | Accepted (M2) |

See also: [trade-off matrix](trade_offs/trade_off_matrix.md) · [failure catalog](failures_and_postmortems/failure_catalog.md) ·
[M1 report](milestones/M1_foundation_report.md) · [M2 report](milestones/M2_mutations_and_datasets_report.md) ·
[M3 report](milestones/M3_impact_and_self_healing_report.md) · [M4 report](milestones/M4_rca_agent_report.md) ·
[M5 report + retrospective](milestones/M5_final_benchmark_retrospective.md) · [deferred work](04_deferred_and_future_work.md)
