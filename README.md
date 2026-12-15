# erp-agent-qa

A **self-healing QA and root-cause-analysis (RCA) agent** for multi-service ERP systems. It is evaluated against a simulated
**Order-to-Cash (O2C)** sandbox. The system is a hybrid: deterministic code decides pass/fail, and LLM/VLM components
(added from Milestone 3 on) only help with *how to interact* with a drifting UI and *where to look* when something breaks.

> **Project status: Milestone 1 of 5 complete.** The mock ERP, telemetry and the deterministic happy-path journey work and are
> tested. Self-healing, impact analysis, the RCA agent and the benchmark suite **do not exist yet**. No agent or benchmark
> numbers are reported anywhere in this repo, because none have been measured.

## What exists today (M1)

| Component | Path | Notes |
|---|---|---|
| Core contracts (Pydantic v2) | `src/erp_qa/core/schemas.py` | Journeys, UI/API actions, DB/API/UI/invariant assertions, run results, telemetry spans, RCA verdicts |
| Mock O2C ERP: 4 services + console | `mock_erp/` | CRM/Order, Inventory/Warehouse, Billing/Tax, Fulfillment/Notification, server-rendered operator console |
| Local OTLP collector + span query API | `mock_erp/collector/app.py` | Receives standard OTLP/HTTP protobuf and indexes spans by `qa.run_id` in SQLite |
| Deterministic journey executor (static baseline) | `src/erp_qa/execution/journey_executor.py` | Playwright with literal selectors; no healing |
| Deterministic assertion engine + invariants | `src/erp_qa/verification/assertions.py` | Read-only DB checks, API checks, independent tax oracle |
| Trace-connectivity checker | `src/erp_qa/telemetry/trace_check.py` | One trace per run, no orphans or duplicates, required service hops present |
| Golden happy-path journey | `journeys/golden/o2c_happy_001.yaml` | 7 steps, 18 assertions, expected values derived by hand from seed data |

## Quickstart

```bash
pip install -e ".[dev]"
# Playwright needs a Chromium: `playwright install chromium`, or set ERP_QA_CHROMIUM=/path/to/chrome
python -m mock_erp up            # one command: collector + 4 services + UI  (http://127.0.0.1:8100)
# in another shell:
python -m erp_qa.cli run journeys/golden/o2c_happy_001.yaml
python -m erp_qa.cli gate m1 --tree     # M1 exit criteria; writes var/reports/m1_gate.json
python -m pytest tests -q               # unit + e2e (e2e boots its own stack on ports 18100-18104/14318)
```

Ports can be changed with `ERP_BASE_PORT` (default 8100) and `ERP_COLLECTOR_PORT` (default 4318). Runtime state goes in `ERP_VAR_DIR`
(default `./var`).

## Architecture (M1)

```
  erp-qa runner (Playwright) ── traceparent + baggage(qa.journey_id, qa.run_id, qa.step_id) ──┐
        │ read-only SQLite asserts                                                             ▼
        │                                         ┌──────────── UI console :8100 ────────────┐
        │                                         ▼                                          │
        │                               CRM / Order :8101  ── orchestrated O2C saga ──┐       │
        │                       ┌───────────────┼──────────────────┐                 │       │
        │                       ▼               ▼                  ▼                 │       │
        │              Inventory :8102   Billing/Tax :8103   Fulfillment :8104 (event: order_confirmed)
        │                       └─────── all spans (OTLP/HTTP) ──────► local collector :4318 ──► traces.sqlite3
        └──────────────────────────────────────────────────────────────────────────────────────┘
```

More detail: [`docs/engineering_notes/00_system_overview_and_architecture.md`](docs/engineering_notes/00_system_overview_and_architecture.md).

## Measured results

Only the Milestone 1 gate has been measured so far. See
[`docs/engineering_notes/milestones/M1_foundation_report.md`](docs/engineering_notes/milestones/M1_foundation_report.md) for the
actual output and the environment it ran in. Benchmark tables (heal rate, false-pass rate, RCA accuracy, and so on) will appear here
only once `benchmarks/run_eval.py` exists and has produced them (Milestone 5).

## Roadmap

M1 foundation ✅ · M2 fault injectors, dataset adapters, 30+ journeys, static baseline ⏳ · M3 impact analysis and hybrid
self-healing · M4 trace/log RCA agent · M5 benchmark suite, ablations, final docs.
