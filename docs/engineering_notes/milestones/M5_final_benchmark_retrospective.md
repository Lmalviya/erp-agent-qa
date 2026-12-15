# M5 · End-to-End Benchmark, Ablations & Retrospective

* **Status:** Done. Every number below is copied from a results file produced by code at the revision named next to it.
* **Code:** `2511371` (suite, report, local Tier-2 backend). The Tier-2 shadow ablation (`benchmarks/tier2_shadow.py`) was added
  afterwards and carries its own revision in its results file.
* **Results:**
  * `benchmarks/results/m5_eval.json`: all 5,580 runs (`2511371`);
  * `m5_eval_report.{md,json}`: the tables;
  * `m5_tier2_shadow.{md,json}`: the Tier-2 ablation.
* **Related:** [overview](../00_system_overview_and_architecture.md) · [ADR-002](../decisions/ADR-002_hybrid_grounding_routing.md) ·
  [ADR-003](../decisions/ADR-003_rca_trace_indexing.md) · trade-offs §15–16 · [failure catalog](../failures_and_postmortems/failure_catalog.md) ·
  [deferred work](../04_deferred_and_future_work.md)

## 1. What was built

| Component | Path | Role |
|---|---|---|
| Suite runner | `benchmarks/run_eval.py` | Seeds × configurations × (clean + 19 faults) × 31 journeys; impact evaluation per seed; RCA on every non-passing hybrid run; checkpointed (`<out>.partial.jsonl`) and resumable |
| Report | `benchmarks/report.py` | Per seed, across seeds (mean [min–max]) and pooled (k/n, Wilson 95 %); paired McNemar; stability; tokens and cost; per fault |
| Local Tier-2 backend | `erp_qa.grounding.tier2.OllamaTier2` | Same set-of-marks prompt (`grounding_prompt`) and closed answer validation (`_checked`) as the Claude backend; served by a local VLM through Ollama |
| Tier-2 shadow ablation | `benchmarks/tier2_shadow.py` | The VLM chooses on *every* grounding decision of the clean suite; literal selector = truth |
| Impact evaluation as a function | `benchmarks/run_impact_eval.evaluate` | Reused by the suite with a per-seed random baseline |
| Tests | `tests/unit/test_report.py`, `tests/unit/test_grounding.py` (Ollama backend) | Report arithmetic on hand-made runs; closed-set rejection of invented or missing indices |

Make targets: `make eval-m5`, `make report-m5`.

## 2. Protocol

* **Configurations:**
  * (a) `static`: literal selectors (M2 baseline);
  * (b) `dom_only`: Tier-1 grounder and API contract healing (M3);
  * (c) `hybrid_rca`: Tier 1, plus Tier 2 below τ = 0.5, plus the RCA agent v2 (M4) on every non-passing run.
* **Tier-2 model:** `huggingface.co/ggml-org/Qwen2.5-VL-3B-Instruct-GGUF:Q4_K_M`. It is served by Ollama (built from source) on 4 CPU
  cores, with temperature 0 and seed 0. No Anthropic credentials were available, so the Claude backend did not run.
* **States:** clean, plus each of the 19 faults, with a reset before every run. Ground truth (exposure, root service, category) comes
  from `benchmarks.harness` and the fault registry. No component under test sees it.
* **Seeds:** 0, 1 and 2. A seed shuffles the order of configurations and of (state, journey) runs, and seeds the impact evaluation's
  random baseline. The system is deterministic, so seeds test for order dependence and timing flakiness. They are not independent
  samples, and the Wilson intervals over pooled runs should be read with that in mind.
* **Size:** 3 seeds × 3 configurations × 20 states × 31 journeys = 5,580 runs, plus 3 impact evaluations. The wall clock was 8,819 s
  (about 49 min per seed). No mutation was left active after the final reset.

## 3. Results (`m5_eval_report.md`)

### 3.1 Outcomes

Pooled over 3 seeds. Every per-seed value was identical, so min = max.

| Metric | static | dom_only | hybrid_rca |
|---|---|---|---|
| Clean pass rate | 93/93 | 93/93 | 93/93 |
| Heal success, known drift (7 faults, exposed runs) | 117/387 (0.302) | 387/387 | 387/387 |
| Heal success, held-out drift (4 faults written after the grounder freeze) | 0/201 | 150/201 (0.746) | **201/201** |
| Heal success, all drift | 117/588 (0.199) | 537/588 (0.913) | **588/588** (CI 0.994–1.000) |
| **False-pass rate** (exposed logic/infra/data fault, run passed) | 0/297 | 0/297 | **0/297** (CI 0.000–0.013) |
| Pass rate on runs a fault does not touch | 819/882 | 819/882 | 819/882 |
| Median step latency (pooled) | 55.1 ms | 55.5 ms | 53.8 ms |
| Median journey duration | 739.5 ms | 731.6 ms | 734.4 ms |

* Static's 117 known-drift passes are the two non-breaking drifts (`ui.optional_po_field_added`, `api.billing_currency_field_added`).
* The 63 "untouched" non-passes are all `data.inventory_missing_sku`: the global stock-ledger invariant catches the deleted product
  row in journeys that never order that SKU. These are correct detections that the exposure oracle does not predict; M2 documented them
  as *collateral detection*. They are not false alarms, and they do not enter the false-pass denominator.
* Paired exact McNemar, pooled:

| Comparison | Pairs | Only the first passes | Only the second passes | p |
|---|---|---|---|---|
| dom_only vs static, known drift | 387 | 270 | 0 | 1.1e-81 |
| hybrid_rca vs static, held-out drift | 201 | 201 | 0 | 6.2e-61 |
| hybrid_rca vs dom_only, held-out drift | 201 | 51 | 0 | 8.9e-16 |
| hybrid_rca vs dom_only, known drift | 387 | 0 | 0 | 1 |

* **Stability:** 0 of 620 (state, journey) cells per configuration changed status between seeds.

### 3.2 What Tier 2 actually did

* **Calls:** 51 Tier-2 calls in 5,580 runs (17 per seed). All were `ui.customer_select_relabelled`, and all chose correctly.
* **Speed and tokens:** p50 latency 5.6 s; 68,646 tokens in, 2,217 out; 442 s of CPU time in total.
* **Why this is weak evidence of VLM accuracy:** all 51 calls are the *same decision on the same page*. It is the customer dropdown,
  relabelled "Sold-to party" with id `#client-picker`, and there are only **2 candidates**. So 51/51 shows that the closed-set design
  works end to end and that this one decision is right. It is not an accuracy estimate. The shadow ablation in §3.5 measures the VLM on
  every decision of the clean suite.
* The fast p50 comes from Ollama's prompt cache: identical screenshots reuse the image encoding. A new screenshot took about 55–60 s on
  CPU.

### 3.3 Root-cause analysis (hybrid_rca)

* **Runs analysed:** 360 non-passing fault runs (120 per seed): logic_bug 183, data_fault 111, infra_error 66. No clean run failed.
* **No ui_drift cases:** hybrid healed every drift, so no drift-labelled run reached RCA. Drift classification was measured in M4
  (`m4_rca_v2`, 39 drift runs).

| Method | Top-1 service | Top-3 service | Fault class | Service and class | Held-out service and class | Invalid pointers |
|---|---|---|---|---|---|---|
| **RCA agent v2** | **360/360** | **360/360** | **360/360** | **360/360** | **312/312** | **0 / 1290** |
| agent without the master-data probe | 0.942 | 0.975 | 0.800 | 0.767 | 0.750 | 0 / 1188 |
| first failed assertion's owner | 0.358 | 0.358 | 0.508 | 0.183 | 0.192 | 0 / 303 |
| first error span | 0.017 | 0.017 | 0.267 | 0.000 | 0.000 | 0 / 132 |
| most error logs | 0.033 | 0.033 | 0.183 | 0.000 | 0.000 | 0 / 171 |
| raw-log LLM, local Qwen2.5-7B (M4 replay, not re-run) | 0.057 | — | 0.214 | 0.050 | 0.043 | 2 / 76 |

* Paired McNemar on service and class, agent vs: no-probe 84/0 (p 1e-25); assertion owner 294/0 (p 6.3e-89).
* RCA latency p50: index 148 ms, probe 1.6 ms, decision 0.24 ms. The RCA agent uses no model, so it has no token cost.
* **Read this with M4 §3:** v2's rules were fixed after FAIL-004, on `data.inventory_missing_sku` runs. The other faults' verdicts were
  unchanged from the pre-registered v1. The 1.000 is a reproduction of v2 under a different executor (hybrid, contract healing on). It
  is not new held-out evidence for the fixed fault.

### 3.4 Impact analysis (seed-independent, as expected)

| Mean over 19 changes | impact | impact without process graph | keyword | random (mean [min–max] over seeds) |
|---|---|---|---|---|
| Recall@5 | 0.380 | 0.376 | 0.295 | 0.162 [0.160–0.163] |
| Recall@10 | 0.631 | 0.623 | 0.534 | 0.323 [0.323–0.325] |
| Precision@5 | 0.948 | 0.930 | 0.814 | 0.501 [0.495–0.505] |
| Precision@10 | 0.885 | 0.867 | 0.788 | 0.501 [0.500–0.504] |
| Selection recall / skipped ratio | 1.000 / 0.318 | 1.000 / 0.318 | 1.000 / 0.025 | 0.682 / 0.318 |

### 3.5 Tier-2 shadow ablation (`m5_tier2_shadow.md`)

* **Run:** `python -m benchmarks.tier2_shadow` at `2511371`, wall clock 1,653 s.
* **Protocol:** the journeys run with the static resolver, so all 31 passed. For each grounding decision, the VLM is shown Tier 1's
  top-8 candidates as numbered marks. Truth is the element the literal selector matches. There are at most 5 decisions per distinct
  target (the first journeys that touch it), because a new screenshot costs ~45–60 s on CPU (failure catalog, M5).

| Metric (52 decisions, 11 targets) | Value |
|---|---|
| Truth among the offered candidates | 50/52 |
| Tier-1 top candidate correct | 50/52 (0.962) |
| **VLM correct** | **15/52 (0.288; CI 0.183–0.423)** |
| **VLM wrong pick** | **34/52 (0.654; CI 0.518–0.768)** |
| VLM correct when more than one candidate was offered | 5/42 |
| Answers that were candidate index 0 | 37/49 (all 15 correct answers) |
| Decisions Tier 1 would route below τ: Tier-1 top correct / VLM correct | 5/7 / 0/7 |
| VLM latency p50 / p95 | 44.6 s / 59.7 s |
| Tokens per call p50, in / out | 1,359 / 49 |

* **Conclusion** ([FAIL-005](../failures_and_postmortems/FAIL-005_vlm_heal_explained_by_position_bias.md)): the local 3B VLM has a
  strong position bias. Hybrid's 51/51 heals in the suite match what "always pick the first box" would produce, because
  `#client-picker` is the first candidate on that page. **The M5 suite therefore does not show that Tier 2 adds grounding skill.** It
  shows that the closed-set Tier-2 path works end to end and cannot cause a false pass. Even on the 7 clean decisions Tier 1 would
  route to Tier 2, Tier 1's own top guess (5/7) beat the VLM (0/7).

### 3.6 Tokens and cost per run

| | static | dom_only | hybrid_rca |
|---|---|---|---|
| VLM tokens per run, in / out | 0 / 0 | 0 / 0 | 36.9 / 1.2 |
| LLM tokens for RCA | — | — | 0 |
| Calls to a metered API | 0 | 0 | 0 |
| VLM compute, all 1,860 runs | — | — | 442 s on 4 CPU cores |

* **No dollar figure is given.** The model ran locally, and no metered API was called. A Claude price would need Claude's token counts,
  which were not measured.

## 4. Exit criteria

| Criterion | Evidence | Status |
|---|---|---|
| Fresh clone → quickstart + benchmark command reproduces the metrics | [`m5_repro_check.md`](../../../benchmarks/results/m5_repro_check.md): fresh `git clone` + venv + README commands; quick slice gives the same status and failed assertions on 465/465 runs and the same RCA verdict on 38/38; impact matches the no-OCEL ablation. Latency is not reproduced exactly (shared CPU; different state mix) | ✅ (outcomes); latency is machine-dependent |
| Zero unverified or placeholder numbers in README/docs | Every README number was traced to a results file (§6). "Not run" items stay labelled as such | ✅ |
| Engineering notes complete and cross-referenced | 4 ADRs, 5 FAIL write-ups + catalog, trade-off matrix §1–16, 5 milestone reports, deferred log; the overview indexes them all | ✅ |

## 5. Retrospective

### 5.1 What worked

* **Deterministic verdicts.** False passes were 0/297 in every configuration. Pass/fail never depended on a model, so adding a VLM
  could change *where* the runner clicked but not *what counted as correct*. The VLM's only effect on outcomes was 51 extra correct
  passes.
* **Cheapest-first routing.** 10,785 grounding decisions produced 51 Tier-2 calls (0.47 %). Reveal, wait and field remap solved the
  drifts with no inference at all. The expensive model is in the loop only where Tier 1 abstains.
* **Evidence pointers that are re-resolved.** Across M4 v1, M4 v2 and M5, 2,235 agent pointers (459 + 486 + 1,290) were re-resolved, and 0 were invalid. The same
  validator caught 2 invalid pointers from the 7B LLM baseline, which is what it is for.
* **Telemetry correlation designed in at M1** (run, journey and step ids in baggage). It made M4 cheap: the index is a join, not an
  inference.

### 5.2 Architectural pivots

| When | From | To | Why |
|---|---|---|---|
| M2 (FAIL-002) | Pass/fail | Pass/fail/**inconclusive** → ERROR | Drift that hides a UI value was reported as a business failure |
| M3 (FAIL-003) | Element text as name evidence everywhere | Text is name evidence only for clickables; role from the intent's head noun | A wrong `<h1>` was accepted at 0.51; caught by shadow calibration before the freeze |
| M4 (ADR-003) | "Where is the error?" | **Origin error span** + who supplied the bad input | The error surface (CRM 502) is rarely the root cause (fulfillment crash) |
| M4 (FAIL-004) | Probe consulted only on 4xx errors | Probe also on failing step inputs and failed checks | Data faults that surface without an error |
| M4→M5 | Claude-only LLM/VLM parts | Backend-agnostic: the same prompt and answer set, served by a local model | No credentials; a local model gave real, if weaker, measurements instead of "not run" |
| M5 (FAIL-005) | End-to-end heal counts as the Tier-2 metric | A shadow ablation where the truth is known, reported next to the suite | One repeated decision cannot separate skill from bias |

### 5.3 Failure analysis across the project

The [failure catalog](../failures_and_postmortems/failure_catalog.md) has 5 write-ups and 3 more rows. The pattern: **every bug
that mattered was an oracle gap, not a crash.**
* FAIL-001: a trace gate that checked presence but not absence.
* FAIL-002: verdict semantics.
* FAIL-003: calibration accepted a wrong element.
* FAIL-004: an RCA rule coverage gap.
* FAIL-005: a heal rate credited to a VLM was a position bias. One repeated decision looked like skill.

Each was caught by adding a check of *what should not be there* (duplicates, wrong accepts, misclassifications), not by more of the
same positive tests.

### 5.4 Limits (read before quoting any number)

* **Same authors.** The SUT, the faults and the ground-truth oracle were all written by this project. Held-out drift (written after
  the freeze) and RCAEval (external) are the only partial guards. Perfect scores here mean "solves the faults we built". They do not
  mean "solves ERP QA".
* **Seeds are not samples.** The system is deterministic, so three seeds show stability, not variance over conditions.
* **The VLM is a 3B 4-bit model on CPU, and in the suite it made only one distinct decision.** In the shadow ablation (§3.5) it was
  right on only 15/52 decisions, and it shows a position bias. Hybrid's extra heals must not be read as VLM skill (FAIL-005). Claude-based Tier 2 and the Claude raw-log RCA baseline were never run.
* **RCA v2 was fixed post-hoc for one fault** (M4 §3); RCAEval is the external check on the localisation idea (M4 §2.2).
* **The latencies are from one machine:** 4 vCPU, x86_64, Python 3.13, headless Chromium, and SimpleSpanProcessor (deferred-log M1
  rows).

## 6. Number audit

Every number in `README.md`, this report, FAIL-005 and trade-offs §15–16 was searched for in `benchmarks/results/*.{md,json}`. The
script tokenises numbers and looks each one up after removing thousands separators. The only number not found verbatim was a
rounding (731.6 for 731.56 ms).

Derived figures and their sources:

| Figure | Source |
|---|---|
| 2,235 re-resolved agent pointers | 459 (`m4_rca.md`), 486 (`m4_rca_v2.md`) and 1,290 (`m5_eval_report.md`) |
| 0.47 % Tier-2 call rate | 51 / 10,785 (`m5_eval_report.md`, cost table) |
| 37/49 index-0 answers; 5/42 multi-candidate correct | Computed by `tier2_shadow.summarise`, shown in `m5_tier2_shadow.md` |
| Fresh-clone agreement 465/465 and 38/38 | `m5_repro_check.md` |

Coarse by design: small integers match anywhere. The key figures were also checked by hand against the report JSON.

## 7. Deferred (in [04_deferred](../04_deferred_and_future_work.md))

* Claude Tier 2 and the Claude RCA baseline (needs credentials).
* Tier 2 on ScreenSpot-Pro: the coordinate-grounding protocol differs from set-of-marks.
* Parallel sandboxes for faster suites.
* Drift with more than two plausible candidates, to stress Tier 2.
* A Tier-2 consistency gate (ask twice with permuted numbering, accept only if both answers agree), and `reason` before `index` in the
  schema. Both must be validated on new decisions, not on the 52 above.
