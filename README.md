# erp-agent-qa

A **self-healing QA and root-cause-analysis (RCA) agent** for multi-service ERP systems, evaluated against a simulated
**Order-to-Cash (O2C)** sandbox that we built for the purpose. Deterministic code decides pass/fail. Models are allowed to help only
with *how to interact* with a drifting UI, and the RCA agent explains failures with evidence pointers that are re-checked against the
run's own traces, logs and data.

> **Status: all five milestones done.** Every number below comes from a results file in `benchmarks/results/`, produced by the
> command and revision named beside it. Two Claude-based parts are implemented but **have never run**, because no Anthropic
> credentials were available: the Claude Tier-2 VLM and the Claude raw-log RCA baseline. Both roles were measured instead with **local
> open-weights models on CPU** (Ollama), and they are labelled as such everywhere.

## Headline results (M5, 3 seeds × 3 configurations × 20 states × 31 journeys = 5,580 runs)

From [`m5_eval_report.md`](benchmarks/results/m5_eval_report.md) at `2511371`. Pooled over seeds. Every seed gave identical
per-run outcomes: 0 of 620 cells per configuration changed between seeds.

| Metric | Static baseline | DOM-only agent (Tier 1) | Hybrid DOM+VLM agent + trace RCA |
|---|---|---|---|
| Clean pass rate | 93/93 | 93/93 | 93/93 |
| **Heal success**, known drift (7 faults) | 117/387 (0.302) | 387/387 | 387/387 |
| **Heal success**, held-out drift (4 faults written after the freeze) | 0/201 | 150/201 (0.746) | 201/201 (position bias, not VLM skill: see below) |
| **False-pass rate** (logic/infra/data fault exposed, run passed) | 0/297 | 0/297 | **0/297** (95 % CI 0–1.3 %) |
| **RCA top-1 / top-3 service** (360 non-passing fault runs) | — | — | **1.000 / 1.000** |
| **Fault-classification accuracy** (logic / data / infra) | — | — | **1.000** (183 / 111 / 66 runs) |
| RCA evidence pointers that fail re-resolution | — | — | 0 / 1,290 |
| **Median step latency** | 55.1 ms | 55.5 ms | 53.8 ms |
| **Tokens per run** (VLM, in / out) | 0 / 0 | 0 / 0 | 36.9 / 1.2 |
| Metered API calls (cost in $) | 0 | 0 | 0 (the local VLM used 442 s of CPU over 1,860 runs) |

| Impact analysis (mean over 19 change manifests) | Impact agent | Keyword | Random |
|---|---|---|---|
| **Recall@5 / Recall@10** | **0.380 / 0.631** | 0.295 / 0.534 | 0.162 / 0.323 |
| **Precision@5 / Precision@10** | **0.948 / 0.885** | 0.814 / 0.788 | 0.501 / 0.501 |
| Journeys skipped (all exposed journeys still selected) | 31.8 % | 2.5 % | 31.8 % (selection recall 0.682) |

| RCA comparison on the same 360 runs (service and class both right) | Score |
|---|---|
| RCA agent v2 | **1.000** |
| agent without the master-data probe (ablation) | 0.767 |
| owner of the first failed assertion | 0.183 |
| first error span / most error logs | 0.000 / 0.000 |
| raw-log LLM, local Qwen2.5-7B Q4, M4 replay on 159 runs ([`m4_rca_llm_local.md`](benchmarks/results/m4_rca_llm_local.md)) | 0.050 |

Reproducibility: on a fresh clone, the quick slice below gave the same status and failed assertions on 465/465 runs, and the same RCA verdict on 38/38 ([`m5_repro_check.md`](benchmarks/results/m5_repro_check.md)).

**Read these before quoting them:**
* **Same authors.** The SUT, the faults and the ground truth were written by this project. The held-out drift and the external
  RCAEval results (below) are the only partial guard against that.
* **Hybrid's edge over DOM-only is not evidence of VLM skill.** Its 51 extra heals are one decision (a relabelled dropdown with 2
  candidates) repeated 17 times per seed. The shadow ablation below shows the local VLM almost always picks the first candidate, and
  here the first candidate happened to be right
  ([FAIL-005](docs/engineering_notes/failures_and_postmortems/FAIL-005_vlm_heal_explained_by_position_bias.md)).
* **RCA v2 was fixed post-hoc for one fault** ([FAIL-004](docs/engineering_notes/failures_and_postmortems/FAIL-004_data_fault_without_error_misclassified.md)).
  The pre-registered v1 scored 0.849 on service and class ([`m4_rca.md`](benchmarks/results/m4_rca.md)).
* **Seeds only change run order.** The system is deterministic, so seeds test stability, not variance.

**Tier-2 VLM measured where the truth is known** ([`m5_tier2_shadow.md`](benchmarks/results/m5_tier2_shadow.md)):
* **Setup:** the local Qwen2.5-VL-3B Q4 chose among Tier 1's top-8 candidates on 52 clean-suite decisions (11 targets, at most 5
  each), with the literal selector as truth.
* **Tier 1:** right on 50/52.
* **VLM:** right on **15/52** and wrong on **34/52**; on decisions with more than one candidate, 5/42 right.
* **Bias:** every correct VLM answer was candidate 0, and 37 of its 49 answers were candidate 0.
* **Cost:** p50 44.6 s per call on CPU; 1,359 tokens in and 49 out.
* **Verdict:** this model is not a usable Tier 2. Because pass/fail is deterministic, its wrong picks would surface as failed runs,
  not false passes. Claude was not measured.

**External RCA check, RCAEval** ([`m4_rcaeval.md`](benchmarks/results/m4_rcaeval.md); expected AC@1 under random tie-breaking; our
protocol, so not comparable with published tables):

| Dataset | Ours | Naive | Random |
|---|---|---|---|
| RE3-OB (Online Boutique), traces + logs, 30 cases | **0.933** | 0.000 | 0.091 |
| RE3-SS (Sock Shop), logs only, 30 cases | **0.967** | 0.000 | 0.087 |
| RE1-OB, metrics only, 125 cases | 0.216 (AC@3 0.816) | — | 0.075 |

## Architecture

```
                      ┌──────────────────────── erp-agent-qa ──────────────────────────────────────────┐
 change manifest ───► │ Impact agent: static call graph ∩ clean-trace coverage ∩ data keys (+ OCEL DFG) │──► journeys to run
                      │                                                                                │
 journey YAML ──────► │ Journey executor (Playwright + httpx)                                          │
                      │   locate element:  exact → reveal → busy-wait → DOM/a11y score ≥ τ             │
                      │                    └ below τ: Tier-2 VLM picks one numbered candidate, or none │
                      │   API field drift: learned contract → unique same-type key remap               │
                      │   verdict:         deterministic AssertionEngine (DB / API / UI / invariants)  │
                      │                    PASSED | FAILED | ERROR (inconclusive)  ◄── no model here   │
                      │                                                                                │
                      │ RCA agent (non-passing runs): trace index (spans + logs by span id)            │
                      │   + master-data probe → ranked services, category, evidence pointers           │
                      │   → every pointer re-resolved before the verdict is accepted                   │
                      └─────────┬───────────────────────────────────────────────────────▲──────────────┘
          traceparent + baggage │ (run, journey, step ids)                    spans/logs │ read-only SQL
                                ▼                                                        │
   UI console :8100 ──► CRM/Order :8101 ──► Inventory :8102 · Billing/Tax :8103 · Fulfillment :8104 (event)
        (mock O2C ERP: FastAPI + SQLite per service; 19 reversible fault injectors; /admin/reset)
                                └───── OTLP/HTTP ─────► local collector :4318 ─► traces.sqlite3
```

More detail: [system overview](docs/engineering_notes/00_system_overview_and_architecture.md) (component contracts, trace flow,
outcome semantics, grounding and RCA pipelines).

## Quickstart

Requirements: Python ≥ 3.11 and a Chromium for Playwright. Ollama is optional, needed only for the local Tier-2 VLM and the local
LLM baseline.

```bash
git clone https://github.com/Lmalviya/erp-agent-qa.git && cd erp-agent-qa
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
playwright install chromium          # or set ERP_QA_CHROMIUM=/path/to/chrome
python -m pytest tests -q            # unit + e2e (e2e boots its own stack on ports 18100+/14318)

python -m mock_erp up --detach       # collector + 4 services + console (http://127.0.0.1:8100); stop: python -m mock_erp down
python -m erp_qa.cli run journeys/golden/o2c_happy_001.yaml

# see healing and RCA on one journey
python -m mock_erp mutate apply ui.create_button_renamed
python -m erp_qa.cli run journeys/golden/o2c_happy_001.yaml --config dom_only --no-reset   # healed (semantic)
python -m mock_erp reset
python -m mock_erp mutate apply data.crm_invalid_tax_region
python -m erp_qa.cli run journeys/golden/o2c_api_020.yaml --no-reset --rca                  # verdict + evidence
python -m mock_erp reset
```

Ports: `ERP_BASE_PORT` (default 8100), `ERP_COLLECTOR_PORT` (default 4318). State goes in `ERP_VAR_DIR` (default `./var`).

## Reproducing the benchmarks

```bash
python -m benchmarks.datasets.fetch    # pinned, SHA-256-checked OCEL 2.0 / RCAEval / ScreenSpot-Pro subsets (~360 MB).
                                       # Without OCEL, the impact agent runs without the process graph (its Recall@5 is then 0.376).
# Local models (CPU is fine), only for Tier 2 and the LLM baseline. Install Ollama, then:
ollama serve &
ollama pull huggingface.co/ggml-org/Qwen2.5-VL-3B-Instruct-GGUF:Q4_K_M     # Tier-2 VLM (2.8 GB)
ollama pull huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF:Q4_K_M       # raw-log LLM RCA baseline (~4.7 GB)

python -m mock_erp up --detach
make eval-m5      # = python -m benchmarks.run_eval --seeds 0 1 2   -> m5_eval.json + m5_eval_report.md  (~2.5 h, 4 cores)
make report-m5    # rebuild the tables from m5_eval.json (seconds)
python -m benchmarks.tier2_shadow      # Tier-2 VLM accuracy on every clean-suite grounding decision
```

* **Resumable.** `run_eval` checkpoints every run to `benchmarks/results/<out>.partial.jsonl`, so rerunning the same command resumes.
* **Quick slice.** About 20 min for one seed and 4 faults:
  `python -m benchmarks.run_eval --seeds 0 --only ui.customer_select_relabelled ui.create_button_renamed logic.billing_wrong_gst_rate data.inventory_missing_sku --out slice`.
* **Without Ollama,** hybrid's Tier 2 is logged as `unavailable` (nothing is simulated), and the relabelled-dropdown runs end as
  ERROR, as in DOM-only.
* **Claude instead of the local VLM:** `pip install -e ".[vlm]"`, then `ant auth login` (or set `ANTHROPIC_API_KEY`), then
  `run_eval --tier2 claude`. This has not been measured.

Per-milestone evaluations (all in the Makefile):

| Command | What | Time |
|---|---|---|
| `make baseline-m2` | Static baseline, clean ×3 + each fault ×2 | ~25 min |
| `make calibrate-m3` | Tier-1 shadow calibration of τ on clean pages | — |
| `make eval-m3`, `make impact-m3` | M3 static vs DOM-only vs hybrid; impact vs keyword vs random | ~45 min, ~1 min |
| `make rca-m4`, `make rcaeval-m4` | RCA agent vs baselines on the mock ERP; RCAEval localisation | ~14 min, ~3 min |
| `make rca-llm-local-m4` | Raw-log LLM RCA baseline on a local model (replay of `m4_rca_v2.json`) | ~1.7 h on CPU |
| `make eval-m5`, `make report-m5` | End-to-end suite and tables | ~2.5 h |

## Components

| Component | Path |
|---|---|
| Contracts (Pydantic v2): journeys, actions, assertions, run results, spans, `RCAVerdict` | `src/erp_qa/core/schemas.py` |
| Mock O2C ERP: CRM/Order, Inventory, Billing/Tax, Fulfillment, server-rendered console, OTLP collector | `mock_erp/` |
| 19 reversible fault injectors (UI/API drift, logic, infra, data; 4 held-out drift) | `mock_erp/mutations/` |
| Journey executor, runner configs `static` / `dom_only` / `hybrid` | `src/erp_qa/execution/` |
| Deterministic assertion engine, independent tax oracle, invariants | `src/erp_qa/verification/assertions.py` |
| Tier-1 grounder, Tier-2 set-of-marks VLM (Claude or Ollama), API schema healing | `src/erp_qa/grounding/` |
| Impact agent | `src/erp_qa/impact/` |
| Trace index, RCA agent, master-data probe, evidence validator, baselines, RCAEval localisers | `src/erp_qa/telemetry/otel_client.py`, `src/erp_qa/rca/` |
| Golden suite: 31 journeys (UI, API, mixed; happy and negative paths) | `journeys/golden/` |
| Dataset adapters (OCEL 2.0, ScreenSpot-Pro, RCAEval) and pinned fetcher | `benchmarks/datasets/` |
| Evaluation harness, ground truth, all benchmark scripts | `benchmarks/` |

## Engineering notes

[`docs/engineering_notes/`](docs/engineering_notes/) records how the system evolved:
* the [overview](docs/engineering_notes/00_system_overview_and_architecture.md);
* 4 ADRs;
* the [trade-off matrix](docs/engineering_notes/trade_offs/trade_off_matrix.md);
* 4 failure post-mortems plus the [failure catalog](docs/engineering_notes/failures_and_postmortems/failure_catalog.md);
* milestone reports [M1](docs/engineering_notes/milestones/M1_foundation_report.md) ·
  [M2](docs/engineering_notes/milestones/M2_mutations_and_datasets_report.md) ·
  [M3](docs/engineering_notes/milestones/M3_impact_and_self_healing_report.md) ·
  [M4](docs/engineering_notes/milestones/M4_rca_agent_report.md) ·
  [M5 + retrospective](docs/engineering_notes/milestones/M5_final_benchmark_retrospective.md);
* [deferred work](docs/engineering_notes/04_deferred_and_future_work.md).

Earlier per-milestone results are kept as written at the time:
* M2: [`m2_static_baseline.md`](benchmarks/results/m2_static_baseline.md).
* M3: [`m3_eval.md`](benchmarks/results/m3_eval.md), [`m3_impact.md`](benchmarks/results/m3_impact.md).
* M4: [`m4_rca.md`](benchmarks/results/m4_rca.md), [`m4_rca_v2.md`](benchmarks/results/m4_rca_v2.md).

