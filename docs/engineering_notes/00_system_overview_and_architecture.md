# 00 · System Overview & Architecture

*Living document. Last updated: end of Milestone 1 (2026-12-15).*

## 1. Purpose and the one hard rule

erp-agent-qa covers **test lifecycle automation** for a multi-service ERP: selecting the journeys a change affects, executing
UI/API journeys that heal under UI and schema drift, verifying business state deterministically, and localising root causes
from traces and logs.

**Hard rule:** LLM/VLM components may help with *grounding* (how to interact), *ranking* (which journeys) and *triage* (where to
look). **Only deterministic code produces an `AssertionResult`.** The type system enforces this layering: `AssertionResult` is
built only inside `erp_qa.verification.assertions.AssertionEngine`.

## 2. Components (status at end of M1)

| Layer | Module | Status | Contract |
|---|---|---|---|
| Contracts | `erp_qa.core.schemas` | ✅ M1 | `Journey`, `Step`, `UIAction`/`APIAction`, `DB/API/UI/InvariantAssertion`, `JourneyRunResult`, `TelemetrySpan`, `RCAVerdict` |
| SUT discovery | `erp_qa.core.sandbox` | ✅ M1 | Reads `var/sandbox.json`; erp_qa never imports `mock_erp` |
| Executor (static) | `erp_qa.execution.journey_executor` | ✅ M1 | `JourneyExecutor.run(journey) -> JourneyRunResult`; pluggable `ElementResolver` |
| Assertions | `erp_qa.verification.assertions` | ✅ M1 | Read-only SQLite, HTTP JSON paths, UI text, named invariants |
| Trace check | `erp_qa.telemetry.trace_check` | ✅ M1 | `check_run_trace(collector, run_id) -> TraceCheckResult` |
| Mock ERP | `mock_erp.services.*`, `mock_erp.ui` | ✅ M1 | REST + HTML, SQLite per service, `/admin/reset` |
| Collector | `mock_erp.collector` | ✅ M1 | OTLP/HTTP protobuf in; `/api/spans?run_id=`, `/api/traces/{id}` out |
| Fault injectors | `mock_erp.mutations` | ⏳ M2 | — |
| Dataset adapters | `benchmarks.datasets` | ⏳ M2 | — |
| Impact agent | `impact_agent.py` | ⏳ M3 | — |
| Grounder (Tier 1 DOM/AX, Tier 2 VLM) | `grounder.py` | ⏳ M3 | Plugs in as an `ElementResolver` |
| RCA agent | `otel_client.py`, `rca_agent.py` | ⏳ M4 | Emits `RCAVerdict`; evidence validated against real span ids |
| Benchmarks | `benchmarks/run_eval.py`, `report.py` | ⏳ M5 | — |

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

## 5. Outcome semantics (needed for false-pass accounting)

* `ERROR`: the journey could not be **executed** (an element was not found, a timeout, an unexpected HTTP status). The remaining steps are
  `SKIPPED` and the final assertions are not evaluated. UI drift against the static baseline produces this.
* `FAILED`: the journey executed, but a deterministic assertion was false. Logic and data bugs should produce this.
* `PASSED`: every step executed and every assertion held.

A **false pass** (from M3 on) is a run that reports `PASSED` while a logic or data fault is injected.

## 6. Decision index

| ADR | Title | Status |
|---|---|---|
| [ADR-001](decisions/ADR-001_mock_erp_and_state_reset.md) | Mock ERP topology, telemetry wiring and state reset | Accepted (M1) |
| ADR-002 | Hybrid grounding routing | To be written in M3 |
| ADR-003 | RCA trace indexing | To be written in M4 |

See also: [trade-off matrix](trade_offs/trade_off_matrix.md) · [failure catalog](failures_and_postmortems/failure_catalog.md) ·
[M1 report](milestones/M1_foundation_report.md) · [deferred work](04_deferred_and_future_work.md)
