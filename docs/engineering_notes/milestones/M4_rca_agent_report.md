# M4 · Root-Cause Analysis Agent Report

* **Status:** Done. The criterion "beats a naive raw-log LLM baseline" is measured against a **local open-weights model**
  (Qwen2.5-7B-Instruct, Q4_K_M, CPU via Ollama; §2.3). The Claude variant of the baseline still has **not run** (no Anthropic
  credentials), and beating a 7B quantised model is a weaker claim than beating a frontier model.
* **Code:**
  * `954fa1a`: agent v1, index, baselines, eval harnesses.
  * `c29db6c`: agent v2 (the [FAIL-004](../failures_and_postmortems/FAIL-004_data_fault_without_error_misclassified.md) fix) and
    the RCAEval runner fix.
* **Results:** `benchmarks/results/m4_rca.{md,json}` (v1 @ `954fa1a`), `m4_rca_v2.{md,json}` (v2 @ `c29db6c`),
  `m4_rcaeval.{md,json}` (@ `c29db6c`), `m4_rca_llm_local.{md,json}` (local LLM baseline @ `897f9ba`).
* **Decisions:** [ADR-003](../decisions/ADR-003_rca_trace_indexing.md) · trade-offs §12–14 · deferred-log rows marked M4.

## 1. What was built

| Piece | Where | What it does |
|---|---|---|
| Trace index | `erp_qa/telemetry/otel_client.py` | `OtelClient.index(run_id)` gives a `TraceIndex`: collector spans plus JSONL service logs joined by span id. Each log line has a stable `log:<svc>:<line>` ref. The index provides parent/child links, error spans, *origin* error spans and the caller of a SERVER span. `LogStore` tails the log files incrementally. |
| Reference-data probe | `erp_qa/rca/refdata.py` | Read-only diff of master tables (customers, products, tax_rates) against the baseline snapshots. |
| RCA agent | `erp_qa/rca/rca_agent.py` | Weighted, evidence-carrying signals produce an `RCAVerdict` (ranked services, category, confidence, summary, evidence pointers). No model calls. |
| Evidence validator | `erp_qa/rca/evidence.py` | Resolves every pointer of every verdict (span id + trace id, log line + verbatim quote, assertion id, diff, grounding record). |
| Baselines | `erp_qa/rca/baselines.py`, `erp_qa/rca/llm.py` | First error span, most warning/error logs, first failed assertion's owner. Raw-log LLM: Claude with a closed structured-output schema, behind an availability check. |
| RCAEval localisers | `erp_qa/rca/localise.py` | Trace (callee-attributed errors + latency shift), log (new error templates, service mentions, volume drop), metric (BARO-style robust z). Tie-aware AC@k. |
| Harnesses | `benchmarks/run_rca_eval.py`, `benchmarks/run_rcaeval_eval.py` | The evaluations below. |
| Tests | `tests/unit/test_rca.py` (24), `tests/unit/test_localise.py` (11) | Synthetic traces and DBs; no stack needed. |

## 2. Exit-criteria evidence

### 2.1 Localises the root service and classifies the fault, on the mock ERP ✅

**Protocol** (`run_rca_eval.py`):

* For each of the 19 catalogued faults × 31 golden journeys: reset, inject the fault, run with the M3 `dom_only` executor.
* Every **non-passing** run (159 of 589) is analysed before the next reset.
* Ground truth (`root_service`, `rca_label`) comes from the fault registry; no RCA component reads it.
* Clean control: 31/31 journeys passed, so there was nothing to explain. No mutation was left active after the final reset.

The 159 analysed runs:

* by category: ui_drift 39, logic_bug 61, infra_error 22, data_fault 37;
* by status: 101 FAILED, 58 ERROR;
* 21 of them were *not* predicted by the exposure oracle (collateral failures). They are included: they are real failures with a
  known cause.

The other 9 faults (healed or non-breaking drift) produced no non-passing run, so they had nothing to analyse.

**Development split.** The rules were written while looking at the first two exposed journeys per fault: 20 runs, tagged `dev`.
The other 139 runs are `heldout`.

**Agent v1, pre-registered result** (`m4_rca.md`, @ `954fa1a`):

| Method | Loc. top-1 | Category | Joint (service and category) | Held-out joint | Invalid pointers |
|---|---|---|---|---|---|
| **agent v1** | **0.981** (156/159) | **0.849** (135/159) | **0.849** (135/159), CI95 0.785–0.896 | **0.827** (115/139) | **0 / 459** |
| agent v1 without the master-data probe | 0.956 (152/159) | 0.849 | 0.824 (131/159) | 0.813 (113/139) | 0 / 452 |
| baseline: first error span | 0.013 (2/159) | 0.201 | 0.000 | 0.000 | 0 / 45 |
| baseline: most error logs | 0.025 (4/159) | 0.138 | 0.000 | 0.000 | 0 / 57 |
| baseline: failed assertion's owner | 0.409 (65/159) | 0.522 | 0.277 (44/159) | 0.288 | 0 / 123 |
| baseline: raw-log LLM, local Qwen2.5-7B Q4 (§2.3) | 0.057 (9/159) | 0.214 | 0.050 (8/159) | 0.043 (6/139) | 2 / 76 |
| baseline: raw-log LLM, Claude | **not run**: no Anthropic credentials | | | | |

**Paired test.** Exact McNemar on top-1 localisation (cells: runs only the agent got right / runs only the baseline got right):

| Agent vs. | Agent only | Baseline only | p |
|---|---|---|---|
| first error span | 154 | 0 | 8.8e-47 |
| most error logs | 152 | 0 | 3.5e-46 |
| assertion owner | 91 | 0 | 8.1e-28 |

**What v1 got wrong.** All 24 misses are `data.inventory_missing_sku`:

* 21 runs: right service, called `logic_bug`. A global stock-ledger invariant failed without any error.
* 3 runs: `unknown`. A UI dropdown timed out on the deleted SKU.

The cause and the fix are in FAIL-004. Every other fault type was 100 % correct in v1.

**Agent v2, post-hoc fix** (`m4_rca_v2.md`, @ `c29db6c`): **159/159 joint** (CI95 0.976–1.000), 0 invalid pointers out of 486.

* The 131 runs of the other faults have **identical verdicts** in v1 and v2 (checked run by run), so the fix caused no regression.
* The improvement (4/28 → 28/28 on `inventory_missing_sku`) was measured on the runs that motivated the fix. **It is not a held-out
  result.** The v2 "held-out" column is therefore not quoted.

**Is the probe pulling its weight?** Without it (`agent_no_probe`) the agent cannot separate *wrong CRM region* from *missing billing
rate*. Their spans and logs are identical: `data.crm_invalid_tax_region` drops from 4/4 to 0/4, blamed on billing. All FAIL-004 cases
also need it (v2 without the probe: 131/159). Every other fault is localised from spans, logs, assertions and grounding alone.

**Why this is not as strong as it looks.**

* The catalogue has 10 fault types that produce failures, and the 159 runs are 31 journeys re-observing those 10 faults. The runs
  are not independent, and the rules encode *kinds* of evidence the authors knew the catalogue contained.
* The agent cannot be wrong on a fault class it was never shown in a way this evaluation would detect, because there is no such
  class here. RCAEval (§2.2) is the external check.

### 2.2 Evaluated on RCAEval ✅ (service localisation)

**Protocol** (`run_rcaeval_eval.py`, @ `c29db6c`, 157 s):

* Formulas were fixed before the full run. The first 2 cases per dataset were inspected while debugging and are reported
  separately; excluding them changes no figure by more than 0.02.
* AC@k is the expected value with uniformly random tie-breaking, so an uninformative ranking scores exactly like random.
* Every reference cited for the top service resolves in the case files: 0 invalid on all three datasets.

| Dataset (cases) | Data | Method | AC@1 | AC@3 | Avg@5 |
|---|---|---|---|---|---|
| RE3-OB (30) | traces + logs | **traces+logs** | **0.933** | 1.000 | 0.977 |
| | | traces only | 0.583 | 1.000 | 0.917 |
| | | traces, no callee attribution (ablation) | 0.000 | 0.131 | 0.156 |
| | | logs only | 0.133 | 0.933 | 0.761 |
| | | naive: most error spans | 0.000 | 0.091 | 0.131 |
| | | naive: most error logs | 0.000 | 0.807 | 0.662 |
| | | random (11 candidates) | 0.091 | 0.273 | 0.273 |
| RE3-SS (30) | logs only | **logs** | **0.967** | 1.000 | 0.987 |
| | | naive: most error logs | 0.000 | 0.867 | 0.713 |
| | | random (11–13 candidates) | 0.087 | 0.262 | 0.262 |
| RE1-OB (125) | metrics only | **metrics** (robust z) | **0.216** | 0.816 | 0.683 |
| | | random (≈13 candidates) | 0.075 | 0.224 | 0.224 |

Reading these:

* **Surface vs. root carries over.**
  * On RE3-OB the faulty service often emits no spans after injection, and only its callers record errors. Blaming the emitter
    (`traces_no_callee`, and the naive "most error spans") scores **0.00 AC@1**.
  * Attributing a client span's error to the callee in its operation name gives 0.58 on its own. Fused with log novelty it gives
    0.93; the last miss is fault type f4, at 0.667.
  * The naive "most error logs" scores 0.00 AC@1 on both RE3 datasets: the loudest service is the frontend.
* **Logs-only RE3-SS is high (0.967)**, mostly from new error templates and from other services' error lines that name the root.
  Two cautions:
  * RE3-OB has only 4 distinct root services (email 15, ad 9, cart 3, currency 3) and RE3-SS has 3 (carts 12, front-end 9,
    orders 9), so 30 cases are far fewer independent tests than they look.
  * These are our numbers under our protocol (inject time known; expected AC@k with random tie-breaking). They are **not**
    comparable to published RCAEval tables without re-running those methods under the same protocol, which was not done.
* **Metrics-only RE1-OB is weak at AC@1 (0.216)** and reasonable at AC@3 (0.816).
  * A single robust-z max is dominated by near-constant columns with tiny IQRs.
  * Packet-loss faults (0.04) barely move resource metrics at all.
  * This is reported as a reference point. Metric RCA is outside the trace/log scope of M4 (deferred: full BARO/RCD/CIRCA).
* No category accuracy is claimed on RCAEval: its fault types (cpu/mem/disk/delay/loss; code-level f1–f5) do not map onto the QA
  categories without an invented mapping.

### 2.3 Beats a naive raw-log LLM baseline ✅ (local 7B model only; Claude variant not run)

* **Setup** (`benchmarks/run_rca_llm_eval.py`, `erp_qa.rca.llm.OllamaRawLogBaseline`):
  * Ollama built from source (prebuilt downloads are blocked in this environment); model
    `huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF:Q4_K_M` on 4 CPU cores.
  * Same prompt and closed answer schema as the Claude variant (Ollama `format` = JSON schema); temperature 0, seed 0,
    `num_ctx` 8192.
  * Input: only the run's raw JSONL log lines with their refs. Offline paired replay of the 159 runs in `m4_rca_v2.json`
    (identical runs, agent verdicts @ `c29db6c`); pointers go through the same validator.
* **Result** (`m4_rca_llm_local.md`):

| Method | Loc. top-1 | Category | Joint | Held-out joint | "unknown" answers | Invalid pointers |
|---|---|---|---|---|---|---|
| agent v2 | 1.000 | 1.000 | 1.000 (159/159) | 1.000 | 0.000 | 0 / 486 |
| agent without probe | 0.956 | 0.849 | 0.824 (131/159) | 0.813 | 0.019 | 0 / 452 |
| raw-log LLM (local 7B) | 0.057 (9/159) | 0.214 | 0.050 (8/159) | 0.043 (6/139) | 0.585 | 2 / 76 |

* Exact McNemar, agent v2 vs LLM: top-1 150/0, p = 1.4e-45; joint 151/0, p = 7.0e-46. Agent without probe vs LLM: joint 126/3,
  p = 1.1e-33.
* **Where the LLM was right:** all 5 `data.billing_missing_tax_rate` runs and 3 of 28 `data.inventory_missing_sku` runs: faults
  whose root service logs an explicit error. Elsewhere it says `unknown` (ui_drift, logic bugs: the logs show nothing wrong) or blames
  the service that logged the error rather than the one that caused it (`infra.fulfillment_event_500` → inventory 19/22;
  `logic.crm_drops_customer_email` → fulfillment 22/22; `data.crm_invalid_tax_region` → billing 4/4).
* **Cost:** p50 42 s, p95 54 s per run on CPU (1.7 h total); p50 tokens 1083 in / 86 out. Agent: 0.21 ms.
* **Status counts:** 158 ok, 1 `error` (Ollama HTTP 500 on one run; scored as a miss, not retried). 2 pointers quoted text that is
  not in the cited log line.
* **Limits of this claim:**
  * A 7B 4-bit model is far weaker than the frontier model the baseline was written for. The criterion is met against *this*
    baseline only; the Claude variant stays deferred.
  * Raw logs alone do not contain the signal for ui_drift and logic faults (no error is logged); part of the gap is the input, not
    the model. That is the point of the "naive raw-log" baseline, but it bounds what any model could score on it.

### 2.4 Output follows `RCAVerdict`; no hallucinated span ids ✅

* Every agent verdict is a validated `RCAVerdict`. The schema refuses a classified verdict without evidence, and a suspect that is not
  ranked first.
* Evidence was resolved by `erp_qa.rca.evidence.invalid_evidence`:
  * v1: **0 invalid out of 459** pointers;
  * v2: **0 out of 486**;
  * all baselines: 0;
  * RCAEval: 0 invalid references.
* The validator itself is tested against fabricated span ids, wrong quotes, missing log lines and missing diffs
  (`test_validator_flags_fabricated_span_log_quote_and_diff`).
* **The count of zero is by construction for the deterministic agent**, which only cites objects it read. The validator exists for
  the LLM baseline and any future LLM narrator, whose pointers are not guaranteed.

### 2.5 Latency (v1 run; v2 is within 2 ms on every stage)

| Stage | p50 | p95 |
|---|---|---|
| Index (collector + logs; includes the 0.1 s settle poll) | 150 ms | 168 ms |
| Probe (read-only SQLite diff) | 1.6 ms | 2.0 ms |
| Agent decision | 0.21 ms | 0.38 ms |

### 2.6 M4 engineering notes ✅

* [ADR-003](../decisions/ADR-003_rca_trace_indexing.md): trace indexing, evidence-first verdicts and the probe assumption.
* [FAIL-004](../failures_and_postmortems/FAIL-004_data_fault_without_error_misclassified.md) and two more catalog rows (RCAEval callee
  bug, header-only traces crash).
* Overview §2 and §8, trade-offs §12–14, deferred log.

## 3. Overfitting guards

* **Dev/held-out split** on the mock ERP. The rules were written on 20 runs; v1 numbers are given on the other 139 runs as well.
* **v1 is the headline result.** v2's gain is labelled post-hoc, and its no-regression check covers the 131 runs of all other faults.
* **RCAEval formulas were fixed before the full run.** They are not fitted to labels. The two debug cases per dataset are reported
  separately. The one bug found on them (callee resolution) was a wrong implementation of the declared idea, not a new idea.
* **Tie-aware AC@k**, so naive all-zero rankings are not lifted by alphabetical tie-breaks.
* **Ablations reported, not hidden:** `agent_no_probe` and `traces_no_callee`.

## 4. Issues hit

| Issue | Effect | Resolution |
|---|---|---|
| FAIL-004: data fault without an error | 24/159 misclassified in v1 | Probe consulted for step inputs and failed checks (v2) |
| Downstream checks outvoted the origin on a UI journey (smoke set) | 1/20 dev runs wrong before the first commit | Checks after an unexpected origin error count ×0.25 (ADR-003 §2) |
| RCAEval: silent callee not a candidate (AdService emits no spans) | RE3-OB trace AC@1 = 0 on the dev cases | Resolve callee names against services in spans or logs |
| RE3-SS header-only `traces.csv` crashed the summary | No results lost | Trace methods only with spans; per-method n |
| No Anthropic credentials | Claude LLM baseline not run | Local open-weights baseline run instead (§2.3); Claude variant deferred |
| Ollama / model downloads blocked (ollama.com, GitHub releases, hf.co) | No prebuilt binary | Built Ollama from source; pulled the GGUF via the allowed `huggingface.co` host |
| One Ollama HTTP 500 | 1/159 LLM answers missing | Scored as a miss; reported |

## 5. Not done / deferred (in [04_deferred](../04_deferred_and_future_work.md))

* Running the Claude raw-log LLM baseline (needs credentials); larger local models. An LLM narrator over validated evidence.
* RCA notices for runs that passed only thanks to healing. Payload capture for hop-by-hop data loss.
* A production replacement for the snapshot probe (audit log / CDC). Full metric RCA (BARO/RCD/CIRCA) and RCAEval RE2.

## 6. Next: Milestone 5

`benchmarks/run_eval.py` and `report.py`: a multi-seed comparison of static vs. DOM-only vs. hybrid+RCA over the same fault suite,
and the final README with only measured results. Tier-2 VLM and the Claude LLM baseline stay "not run" unless credentials are configured.
