# ADR-001 · Mock ERP topology, telemetry wiring and state reset

* **Status:** Accepted (Milestone 1, 2026-12-15)
* **Related:** [trade-off matrix §1–4](../trade_offs/trade_off_matrix.md), [FAIL-001](../failures_and_postmortems/FAIL-001_duplicate_server_spans.md), [M1 report](../milestones/M1_foundation_report.md)

## Context

The QA/RCA agent needs a system under test (SUT) that (a) has real cross-service causality, so RCA has something to localise,
(b) can be reset to an identical state in milliseconds so that hundreds of benchmark runs are independent, and (c) emits
standard OpenTelemetry so the RCA tooling is not tied to a bespoke format. It must also run on one laptop with one command
(anti-over-engineering constraint).

## Decisions

1. **Four FastAPI processes plus a stateless server-rendered UI, with database-per-service SQLite.** Separate processes give real
   network hops and real W3C context propagation. In-process routers would have made the traces fake. Every service owns its own
   file, so a data fault in one service cannot be "seen" through a shared DB join.
2. **The CRM orchestrates the confirm saga (fan-out), rather than a choreographed chain.** Failure attribution stays crisp: the
   orchestrator records *which* step failed (`failure_reason`) and runs compensations. A chain (CRM→Inventory→Billing→Fulfillment)
   would make every downstream failure look like an Inventory failure from CRM's point of view. The gate therefore checks the edges
   `ui→crm`, `crm→inventory`, `crm→billing` and `crm→fulfillment` rather than a linear path.
3. **Reset by snapshot and restore through the SQLite online-backup API.** On boot each service builds its schema and seed into
   `snapshots/<svc>.baseline.sqlite3`. `POST /admin/reset` copies it back over the live DB. Measured server-side at 1.5–2.1 ms per
   service. Because `sqlite_sequence` lives inside the file, AUTOINCREMENT counters reset too, so generated ids are identical on
   every run (the golden journey asserts `order.id == invoice_id == reservation_id == shipment_id == 1`).
4. **A local OTLP/HTTP collector (FastAPI + SQLite) instead of Jaeger or the OTel Collector.** Services use the stock
   `OTLPSpanExporter`, so the wire format is standard and a real collector can replace this one by changing a port. The local
   collector adds one thing a stock collector lacks: an indexed `GET /api/spans?run_id=` query. M4's `otel_client` needs it.
5. **Manual propagation instead of the auto-instrumentation packages, and FastAPI's *native* telemetry turned off.** This makes
   the propagation path explicit, makes ERROR status on 5xx deterministic, and keeps behaviour stable across FastAPI versions (see
   FAIL-001 for why the native telemetry is disabled).
6. **QA correlation goes through W3C baggage, not custom headers.** `qa.journey_id`, `qa.run_id` and `qa.step_id` propagate through
   every hop without any service code knowing about QA, and a span processor stamps them onto every span.
7. **`SimpleSpanProcessor` (synchronous export).** A span is in the collector before the HTTP response returns, so the trace check
   never races a batch flush. The cost is measurable: see the trade-off matrix.
8. **The QA agent discovers the SUT only through `var/sandbox.json`.** `erp_qa` never imports `mock_erp`, so the agent can be pointed at
   another sandbox with a different manifest.

## Consequences

* (+) The M1 gate is deterministic: 5/5 passes, an identical state fingerprint, 37 spans per run.
* (+) Reset is not the bottleneck. A journey takes about 1.4 s, a reset about 2 ms server-side (about 76 ms client-side, which is HTTP
  plus process overhead).
* (−) Synchronous export inflates per-hop client latency (a client span is about 20–27 ms while its server span is about 1.5 ms). Step
  latencies measured in M3 must be compared within this same setup, never against external numbers.
* (−) Reset is not atomic across the four services. This is fine for sequential runs, but parallel runs would need one sandbox per
  worker (logged in deferred work).
