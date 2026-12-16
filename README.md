# erp-agent-qa

**Automated end-to-end testing for multi-service business systems: tests that survive UI changes, and failure reports that
point to the service that actually broke.**

Testing an ERP (orders, stock, invoices, shipping) end to end is painful for two reasons:

1. **UI tests break on cosmetic changes.** Rename a button or move a field into a tab, and every test that used it fails, even
   though the business process still works.
2. **When a test fails for real, the error rarely names the culprit.** A `502` in the order service may be a crash in fulfillment.
   A wrong invoice total may come from bad master data in CRM.

This project tackles both, on a small but realistic **Order-to-Cash** sandbox included in the repo. One rule runs through all of it:
**pass/fail is always decided by deterministic checks** (database rows, API values, business invariants), never by a language model.

## What it does

| Capability | In one sentence |
|---|---|
| **Self-healing test runner** | When a selector stops matching, it finds the element the way a person would (role, label, text, context) and logs how it did. It also adapts when an API renames a field. |
| **Root-cause analysis** | For a failed run, it reads the run's traces and logs, finds where the error *started*, checks for changed master data, and names the faulty service and fault type, citing evidence. |
| **Evidence you can verify** | Every piece of evidence (span id, log line, failed check, data diff) is re-checked against the real run before the verdict is shown. |
| **Test selection** | Given a code change, it ranks which tests can be affected, so CI can skip the rest. |
| **A sandbox to try it on** | Four FastAPI services plus a web console, OpenTelemetry tracing, 31 test journeys, and 19 switchable faults (UI drift, logic bugs, crashes, bad data). |

## Try it in five minutes

You need Python 3.11+ and a Chromium for Playwright.

```bash
git clone https://github.com/Lmalviya/erp-agent-qa.git && cd erp-agent-qa
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
playwright install chromium            # or point ERP_QA_CHROMIUM at an existing Chrome/Chromium

python -m mock_erp up --detach         # start the sandbox; the console is at http://127.0.0.1:8100
python -m erp_qa.cli run journeys/golden/o2c_happy_001.yaml     # one order-to-cash test: should PASS
```

**See a test heal itself:**

```bash
python -m mock_erp reset                                          # fresh data
python -m mock_erp mutate apply ui.create_button_renamed        # rename the "create order" button
python -m erp_qa.cli run journeys/golden/o2c_happy_001.yaml --config static   --no-reset   # literal selectors: ERROR
python -m mock_erp reset && python -m mock_erp mutate apply ui.create_button_renamed      # fresh data, same fault
python -m erp_qa.cli run journeys/golden/o2c_happy_001.yaml --config dom_only --no-reset   # self-healing: PASSED
```

**See a root-cause report:**

```bash
python -m mock_erp reset && python -m mock_erp mutate apply data.crm_invalid_tax_region   # corrupt a customer's tax region in CRM
python -m erp_qa.cli run journeys/golden/o2c_api_020.yaml --no-reset --rca
# -> the billing service rejects the order, but the verdict blames CRM (data_fault) and cites the evidence
python -m mock_erp reset
python -m mock_erp down                # stop the sandbox
```

Other useful commands:
* `python -m mock_erp mutate list`: all 19 faults.
* `python -m pytest tests -q`: the test suite. The end-to-end tests start their own sandbox on separate ports.

## How it works

```
 code change ──► Test selection: call graph ∩ coverage from clean traces ∩ data keys ──► tests to run
                                                                                        │
 test (YAML) ──► Runner (Playwright + HTTP)                                             ▼
                   find element: exact selector → reveal hidden tab → wait if page busy
                                 → score DOM/accessibility candidates → (optional) vision model picks one of them
                   API field renamed? → remap via the last known-good response shape
                   verdict: deterministic checks only → PASSED / FAILED / ERROR
                                                         │ not passed
                                                         ▼
                 Root-cause agent: traces + logs (joined by span id) + master-data diff
                   → suspected service, fault type, evidence → every pointer re-checked

 Sandbox: console ─► CRM/Order ─► Inventory · Billing/Tax · Fulfillment   (FastAPI + SQLite, OpenTelemetry → local collector)
```

Design details: the [system overview](docs/engineering_notes/00_system_overview_and_architecture.md).

## Results

These come from one benchmark run: 3 configurations × (clean + 19 faults) × 31 tests × 3 run orders, 5,580 runs in total. Every
run order gave identical outcomes. Full tables are in [`benchmarks/results/m5_eval_report.md`](benchmarks/results/m5_eval_report.md).

| | Fixed selectors | Self-healing (DOM) | Self-healing + vision model + RCA |
|---|---|---|---|
| Tests passing after UI/API drift that breaks nothing in the business process | 20 % (117/588) | 91 % (537/588) | 100 % (588/588)* |
| **False passes** (a real bug was present, test still passed) | 0/297 | 0/297 | 0/297 |
| Root cause: right service | — | — | 360/360 |
| Root cause: right fault type (logic / data / infra) | — | — | 360/360 |
| Median step time | 55 ms | 56 ms | 54 ms |

\* The last 9 points come from one relabelled dropdown with only two candidates. When the small local vision model was tested
separately, it mostly picks the first candidate on the page, and here that happened to be correct
([details](benchmarks/results/m5_tier2_shadow.md)). Treat it as "the plumbing works", not as proof the vision model is good.

**How the root-cause agent compares** on the same 360 failed runs (service *and* fault type both right):

| Method | Score |
|---|---|
| This agent | **100 %** |
| Same agent without the master-data check | 77 % |
| Blame the owner of the first failed check | 18 % |
| Blame the first error in the trace / the noisiest service | 0 % |
| A 7B open-weights LLM reading the raw logs (159 runs) | 5 % |

**Outside this sandbox:** on the public [RCAEval](https://zenodo.org/records/14590730) microservice datasets, the same
localisation idea picks the faulty service first in 93 % of Online Boutique cases (traces + logs) and 97 % of Sock Shop cases (logs
only). Our protocol differs from the paper's, so the numbers are not directly comparable
([details](benchmarks/results/m4_rcaeval.md)).

**Test selection:** it skips 32 % of the suite and still selects every affected test. Its top 5 picks are affected tests 95 % of the
time (keyword matching: 81 %; random: 50 %).

## Honest limitations

* **It only runs against the included sandbox.** Service names, database queries and business invariants are written for it. Using
  it on a real ERP needs an adapter layer (service map, DB connectors, invariants as config), which does not exist yet.
* **The sandbox, the faults and the expected answers were all written by this project.** Perfect scores mean it solves *these*
  faults. Faults written after the design was frozen, and the external RCAEval data, are the only partial checks against that.
* **The vision-model fallback isn't reliable with the small local model** (right on 15 of 52 test decisions). It is optional, and
  because pass/fail never depends on it, a wrong pick shows up as a failed test, not a false pass. A Claude backend is implemented
  but has not been measured.
* **The full benchmark takes about 2.5 hours** on 4 CPU cores. Runs are sequential.

## Reproducing the numbers

```bash
python -m benchmarks.datasets.fetch    # optional public datasets (OCEL 2.0, RCAEval, ScreenSpot-Pro), checksum-verified, ~360 MB

# optional local models via Ollama (CPU is fine)
ollama pull huggingface.co/ggml-org/Qwen2.5-VL-3B-Instruct-GGUF:Q4_K_M    # vision fallback, 2.8 GB
ollama pull huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF:Q4_K_M      # raw-log LLM comparison, 4.7 GB

python -m mock_erp up --detach
python -m benchmarks.run_eval --seeds 0 1 2       # full benchmark (~2.5 h, resumable) + tables
python -m benchmarks.report                       # rebuild the tables from saved runs (seconds)
python -m benchmarks.tier2_shadow                 # vision-model accuracy where the right answer is known (~30 min)
python -m benchmarks.run_rcaeval_eval             # RCAEval localisation (~3 min, needs the dataset fetch)
```

* **Quick check** (~20 min):
  `python -m benchmarks.run_eval --seeds 0 --only ui.customer_select_relabelled ui.create_button_renamed logic.billing_wrong_gst_rate data.inventory_missing_sku --out slice`.
  On a fresh clone this gave identical outcomes on 465/465 runs ([check](benchmarks/results/m5_repro_check.md)).
* **Without Ollama,** the vision fallback reports `unavailable`, and nothing is simulated.
* **To use Claude as the vision model:** `pip install -e ".[vlm]"`, then `ant auth login` (or set `ANTHROPIC_API_KEY`), then
  `--tier2 claude`.

## Repository layout

| Path | What's there |
|---|---|
| `mock_erp/` | The sandbox: services, web console, trace collector, fault injectors |
| `src/erp_qa/execution/`, `verification/` | Test runner and deterministic checks |
| `src/erp_qa/grounding/` | Self-healing element finding and API field remapping |
| `src/erp_qa/rca/`, `telemetry/` | Root-cause agent, trace/log index, evidence validator |
| `src/erp_qa/impact/` | Test selection |
| `journeys/golden/` | The 31 test journeys (YAML) |
| `benchmarks/` | Benchmark scripts, dataset adapters, saved results |
| `docs/engineering_notes/` | Design decisions, trade-offs, post-mortems of real bugs |

## Further reading

The engineering notes cover why things are built this way:
* [design decisions](docs/engineering_notes/decisions/);
* [trade-offs considered](docs/engineering_notes/trade_offs/trade_off_matrix.md);
* [post-mortems](docs/engineering_notes/failures_and_postmortems/failure_catalog.md), including how the vision-model result above
  was caught;
* [ideas not yet built](docs/engineering_notes/04_deferred_and_future_work.md).
