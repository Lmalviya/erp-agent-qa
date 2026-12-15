# erp-agent-qa

A **self-healing QA and root-cause-analysis (RCA) agent** for multi-service ERP systems. It is evaluated against a simulated
**Order-to-Cash (O2C)** sandbox. The system is a hybrid: deterministic code decides pass/fail, and LLM/VLM components
(added from Milestone 3 on) only help with *how to interact* with a drifting UI and *where to look* when something breaks.

> **Project status: Milestone 4 of 5 complete.** The mock ERP, telemetry, 19 fault injectors, dataset adapters, a 31-journey golden
> suite, the static baseline, the **Tier-1 self-healing grounder**, the **impact agent** and the **deterministic RCA agent** exist and
> are measured. Two Claude-based parts are **implemented but have never run**, because no API credentials were available: the Tier-2 VLM
> fallback and the Claude raw-log LLM RCA baseline. No number exists for either. The raw-log baseline *was* run with a local
> open-weights model (Qwen2.5-7B-Instruct Q4 on CPU via Ollama). The full benchmark suite (M5) does not exist yet.

## What exists today (M1–M4)

| Component | Path | Notes |
|---|---|---|
| Core contracts (Pydantic v2) | `src/erp_qa/core/schemas.py` | Journeys, UI/API actions, DB/API/UI/invariant assertions, run results, telemetry spans, RCA verdicts |
| Mock O2C ERP: 4 services + console | `mock_erp/` | CRM/Order, Inventory/Warehouse, Billing/Tax, Fulfillment/Notification, server-rendered operator console |
| Local OTLP collector + span query API | `mock_erp/collector/app.py` | Receives standard OTLP/HTTP protobuf and indexes spans by `qa.run_id` in SQLite |
| Deterministic journey executor (static baseline) | `src/erp_qa/execution/journey_executor.py` | Playwright with literal selectors; no healing |
| Deterministic assertion engine + invariants | `src/erp_qa/verification/assertions.py` | Read-only DB checks, API checks, independent tax oracle |
| Trace-connectivity checker | `src/erp_qa/telemetry/trace_check.py` | One trace per run, no orphans or duplicates, required service hops present |
| Golden journey suite | `journeys/golden/` | 31 journeys (UI, API, mixed; happy paths + negative paths); expected values from seed + independent oracle |
| Fault injectors | `mock_erp/mutations/` | 19 reversible mutations (4 held-out drift added in M3): UI/schema drift, logic bugs, infra error, data faults |
| Dataset adapters | `benchmarks/datasets/` | OCEL 2.0 (JSON), ScreenSpot-Pro, RCAEval; pinned + SHA-256-verified fetcher |
| Static baseline harness | `benchmarks/harness.py`, `benchmarks/run_baseline.py` | Ground-truth exposure per (fault, journey); writes `benchmarks/results/` |
| Two-tier grounder (M3) | `src/erp_qa/grounding/` | Tier 1: exact → reveal → busy-wait → DOM/accessibility scoring; Tier 2: Claude set-of-marks over the same candidates, only below τ |
| API schema-drift healing (M3) | `src/erp_qa/grounding/schema_heal.py` | Learned contract; unique same-type key remap; comparison stays strict |
| Impact agent (M3) | `src/erp_qa/impact/` | Static call graph + clean-trace coverage + data keys + OCEL DFG → ranked/selected journeys |
| M3 evaluations | `benchmarks/run_m3_eval.py`, `run_impact_eval.py`, `grounding_calibration.py` | static vs dom_only vs hybrid; impact vs keyword vs random |
| RCA trace index (M4) | `src/erp_qa/telemetry/otel_client.py` | Spans + JSONL logs per run, joined by span id; origin error spans |
| RCA agent (M4) | `src/erp_qa/rca/` | Evidence-first `RCAVerdict` (root service + ui_drift/logic_bug/data_fault/infra_error); every pointer re-resolved; baselines incl. raw-log LLM (local 7B run; Claude not run) |
| M4 evaluations | `benchmarks/run_rca_eval.py`, `run_rcaeval_eval.py` | Mock-ERP faults; RCAEval RE1-OB / RE3-OB / RE3-SS |

## Quickstart

```bash
pip install -e ".[dev]"
# Playwright needs a Chromium: `playwright install chromium`, or set ERP_QA_CHROMIUM=/path/to/chrome
python -m mock_erp up            # one command: collector + 4 services + UI  (http://127.0.0.1:8100)
# in another shell:
python -m erp_qa.cli run journeys/golden/o2c_happy_001.yaml
python -m erp_qa.cli gate m1 --tree     # M1 exit criteria; writes var/reports/m1_gate.json
python -m pytest tests -q               # unit + e2e (e2e boots its own stack on ports 18100-18104/14318)

python -m mock_erp mutate list          # fault injectors; `mutate apply <id>`, `mutate revert <id>`, `reset`
python -m benchmarks.datasets.fetch     # optional: pinned OCEL 2.0 / RCAEval / ScreenSpot-Pro subsets (~360 MB)
python -m benchmarks.run_baseline       # static baseline on clean + every fault (stack up; ~23 min)

# M3: self-healing and impact analysis
python -m mock_erp mutate apply ui.create_button_renamed   # inject a drift (undo: python -m mock_erp reset)
python -m erp_qa.cli run journeys/golden/o2c_happy_001.yaml --config dom_only --no-reset   # heals; --no-reset keeps the drift
python -m benchmarks.grounding_calibration   # clean-page shadow calibration of the Tier-1 threshold
python -m benchmarks.run_m3_eval             # static vs dom_only vs hybrid (~45 min)
python -m benchmarks.run_impact_eval         # impact agent vs keyword vs random (~1 min)
pip install -e ".[vlm]"; ant auth login      # optional Tier 2 (or set ANTHROPIC_API_KEY); without it Tier 2 = "unavailable"

# M4: root-cause analysis
python -m mock_erp mutate apply data.crm_invalid_tax_region
python -m erp_qa.cli run journeys/golden/o2c_api_020.yaml --no-reset --rca   # verdict + evidence; then: python -m mock_erp reset
python -m benchmarks.run_rca_eval            # agent vs baselines on every non-passing fault run (~14 min)
python -m benchmarks.run_rcaeval_eval        # RCAEval RE1-OB / RE3-OB / RE3-SS localisation (~3 min; needs the dataset fetch)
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

**Static baseline (M2)**: literal selectors, no healing. Code at commit `68bb85b`; 1,023 runs; full table in
[`benchmarks/results/m2_static_baseline.md`](benchmarks/results/m2_static_baseline.md).

| Metric | Static baseline |
|---|---|
| Clean ERP pass rate | 100.0% (93/93), deterministic across 3 repeats |
| Behaviour-preserving drift that breaks selectors/contracts (5 mutations): exposed runs broken | 100% (180/180) |
| Non-breaking drift (2 mutations): exposed runs broken | 0% (0/78) |
| Real faults (logic/infra/data, 8 mutations): false-pass rate on exposed runs | 0.0% (0/198) |

**Self-healing (M3)**: code at `cedcebc`; 31 journeys × (clean ×2 + 19 mutations) per configuration; full tables in
[`benchmarks/results/m3_eval.md`](benchmarks/results/m3_eval.md).

| Metric (exposed runs) | static | dom_only (Tier 1) |
|---|---|---|
| Clean pass | 62/62 | 62/62 |
| Breaking known drift healed (5 mutations) | 0/90 | **90/90** |
| Held-out drift healed (4 mutations written after the grounder freeze) | 0/67 | **50/67** (74.6 %; misses = one relabelled dropdown that needs Tier 2) |
| False pass on exposed faults (logic/infra/data) | 0/99 | **0/99** (logic bugs 0/61) |
| Paired exact McNemar vs static (known / held-out drift) | — | p = 1.6e-27 / 1.8e-15 |
| Grounding decisions: exact / semantic / reveal / wait / field remap / unresolved | — | 3441 / 84 / 33 / 35 / 22 / 17 |
| Tier-2 calls executed | — | 0 (17 routed below τ; Tier 2 `unavailable` without credentials) |

**Impact analysis (M3)**: code at `9137ddb`; 19 change manifests derived from source; full table in
[`benchmarks/results/m3_impact.md`](benchmarks/results/m3_impact.md). Recall@K is the exact expectation under random tie-breaking.

| Mean over changes | impact agent | keyword | random | ceiling |
|---|---|---|---|---|
| Recall@5 / Recall@10 | **0.380 / 0.631** | 0.295 / 0.534 | 0.160 / 0.323 | 0.407 / 0.664 |
| Skipped-test ratio (with selection recall) | **0.317 (1.0)** | 0.026 (1.0) | 0.317 (0.683) | — |

**Root-cause analysis (M4)**: mock ERP, every non-passing run under 19 faults (159 runs); full tables in
[`m4_rca.md`](benchmarks/results/m4_rca.md) (agent v1 @ `954fa1a`, pre-registered) and
[`m4_rca_v2.md`](benchmarks/results/m4_rca_v2.md) (v2 @ `c29db6c`, after the FAIL-004 fix; post-hoc for the fixed fault).

| Method | Root service top-1 | Category | Service and category | Invalid evidence pointers |
|---|---|---|---|---|
| **RCA agent v1** | **0.981** (156/159) | **0.849** | **0.849** (held-out runs: 0.827) | **0 / 459** |
| RCA agent v2 (post-hoc fix of one fault; other 131 verdicts identical) | 1.000 | 1.000 | 1.000 | 0 / 486 |
| v1 without the master-data probe (ablation) | 0.956 | 0.849 | 0.824 | 0 / 452 |
| First failed assertion's owner | 0.409 | 0.522 | 0.277 | 0 |
| First error span / most error logs | 0.013 / 0.025 | 0.201 / 0.138 | 0.000 / 0.000 | 0 |
| Raw-log LLM, local Qwen2.5-7B Q4 on CPU ([`m4_rca_llm_local.md`](benchmarks/results/m4_rca_llm_local.md); p50 42 s/run) | 0.057 | 0.214 | 0.050 | 2 / 76 |
| Raw-log LLM, Claude | not run (no credentials) | | | |

**RCAEval (M4)**: service localisation, expected AC@1 with random tie-breaking; [`m4_rcaeval.md`](benchmarks/results/m4_rcaeval.md).

| Dataset | Ours | Naive (most error spans / logs) | Random |
|---|---|---|---|
| RE3-OB, traces + logs (30 cases) | **0.933** | 0.000 / 0.000 | 0.091 |
| RE3-SS, logs only (30) | **0.967** | — / 0.000 | 0.087 |
| RE1-OB, metrics only (125) | 0.216 (AC@3 0.816) | — | 0.075 |

These are our numbers under our protocol and are not comparable to published RCAEval tables. Cost and latency tables will appear
here only once M5 has produced them. M1 gate details:
[`M1_foundation_report.md`](docs/engineering_notes/milestones/M1_foundation_report.md).

## Roadmap

M1 foundation ✅ · M2 fault injectors, dataset adapters, 30+ journeys, static baseline ✅ · M3 impact analysis and hybrid
self-healing ✅ (Tier 2 unmeasured) · M4 trace/log RCA agent ✅ (LLM baseline measured with a local 7B model only) · M5 benchmark suite, ablations, final docs.
