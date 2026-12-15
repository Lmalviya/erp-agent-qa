# M5 end-to-end benchmark

Generated 2026-12-15T18:22:20+0000 at git `2511371` by `python -m benchmarks.run_eval` + `python -m benchmarks.report`. Seeds [0, 1, 2]; 31 journeys x 20 states (clean + 19 faults) per configuration and seed. Tier-1 threshold 0.5. Tier 2: `ollama` `huggingface.co/ggml-org/Qwen2.5-VL-3B-Instruct-GGUF:Q4_K_M` (available). Mutations left active after the final reset: none.

Cells: **pooled over seeds** as rate (k/n; Wilson 95%), and **across seeds** as mean [min–max] of the per-seed rates. A seed changes the run order and the impact random baseline; the system itself is deterministic.

## Outcomes (pass/fail decided only by deterministic assertions)

| Metric | static | dom_only | hybrid_rca |
|---|---|---|---|
| Clean pass rate (1 - false alarms) | 1.000 (93/93; 0.960–1.000) | 1.000 (93/93; 0.960–1.000) | 1.000 (93/93; 0.960–1.000) |
| &nbsp;&nbsp;across seeds | 1.000 [1.000–1.000] | 1.000 [1.000–1.000] | 1.000 [1.000–1.000] |
| Heal success, drift faults (exposed runs pass) | 0.302 (117/387; 0.259–0.350) | 1.000 (387/387; 0.990–1.000) | 1.000 (387/387; 0.990–1.000) |
| &nbsp;&nbsp;across seeds | 0.302 [0.302–0.302] | 1.000 [1.000–1.000] | 1.000 [1.000–1.000] |
| Heal success, held-out drift faults | 0.000 (0/201; 0.000–0.019) | 0.746 (150/201; 0.682–0.801) | 1.000 (201/201; 0.981–1.000) |
| &nbsp;&nbsp;across seeds | 0.000 [0.000–0.000] | 0.746 [0.746–0.746] | 1.000 [1.000–1.000] |
| Heal success, all drift | 0.199 (117/588; 0.169–0.233) | 0.913 (537/588; 0.888–0.933) | 1.000 (588/588; 0.994–1.000) |
| &nbsp;&nbsp;across seeds | 0.199 [0.199–0.199] | 0.913 [0.913–0.913] | 1.000 [1.000–1.000] |
| **False-pass rate** (real fault exposed, run passed) | 0.000 (0/297; 0.000–0.013) | 0.000 (0/297; 0.000–0.013) | 0.000 (0/297; 0.000–0.013) |
| &nbsp;&nbsp;across seeds | 0.000 [0.000–0.000] | 0.000 [0.000–0.000] | 0.000 [0.000–0.000] |
| Pass rate on runs a fault does not touch | 0.929 (819/882; 0.910–0.944) | 0.929 (819/882; 0.910–0.944) | 0.929 (819/882; 0.910–0.944) |
| &nbsp;&nbsp;across seeds | 0.929 [0.929–0.929] | 0.929 [0.929–0.929] | 0.929 [0.929–0.929] |
| Median step latency, ms (pooled) | 55.06 | 55.53 | 53.83 |
| &nbsp;&nbsp;per-seed p50 / p95, mean | 55.03 / 275.23 | 56.05 / 269.09 | 54.36 / 264.2 |
| Median clean-run step latency, ms (mean over seeds) | 49.77 | 51.99 | 48.96 |

## Paired comparisons (pooled over seeds, exact McNemar)

| Comparison | Pairs | Only first passes | Only second passes | p |
|---|---|---|---|---|
| dom_only vs static: drift_exposed | 387 | 270 | 0 | 1.05e-81 |
| dom_only vs static: heldout_drift_exposed | 201 | 150 | 0 | 1.4e-45 |
| hybrid_rca vs static: drift_exposed | 387 | 270 | 0 | 1.05e-81 |
| hybrid_rca vs static: heldout_drift_exposed | 201 | 201 | 0 | 6.22e-61 |
| hybrid_rca vs dom_only: drift_exposed | 387 | 0 | 0 | 1 |
| hybrid_rca vs dom_only: heldout_drift_exposed | 201 | 51 | 0 | 8.88e-16 |

## Root-cause analysis (hybrid_rca, every non-passing run under a fault)

360 analysed runs ({'infra_error': 66, 'logic_bug': 183, 'data_fault': 111}); non-passing clean runs: 0. Held-out = runs other than the two per fault the rules were written on (M4).

| Method | Top-1 service | Top-3 service | Fault class | Service and class | Held-out service and class | Invalid pointers |
|---|---|---|---|---|---|---|
| agent | 1.000 (360/360; 0.989–1.000) | 1.000 (360/360; 0.989–1.000) | 1.000 (360/360; 0.989–1.000) | 1.000 (360/360; 0.989–1.000) | 1.000 (312/312; 0.988–1.000) | 0 / 1290 |
| agent_no_probe | 0.942 (339/360; 0.912–0.962) | 0.975 (351/360; 0.953–0.987) | 0.800 (288/360; 0.756–0.838) | 0.767 (276/360; 0.720–0.807) | 0.750 (234/312; 0.699–0.795) | 0 / 1188 |
| baseline:assertion_owner | 0.358 (129/360; 0.310–0.409) | 0.358 (129/360; 0.310–0.409) | 0.508 (183/360; 0.457–0.560) | 0.183 (66/360; 0.147–0.227) | 0.192 (60/312; 0.152–0.240) | 0 / 303 |
| baseline:first_error_span | 0.017 (6/360; 0.008–0.036) | 0.017 (6/360; 0.008–0.036) | 0.267 (96/360; 0.224–0.315) | 0.000 (0/360; 0.000–0.011) | 0.000 (0/312; 0.000–0.012) | 0 / 132 |
| baseline:most_error_logs | 0.033 (12/360; 0.019–0.057) | 0.033 (12/360; 0.019–0.057) | 0.183 (66/360; 0.147–0.227) | 0.000 (0/360; 0.000–0.011) | 0.000 (0/312; 0.000–0.012) | 0 / 171 |

Across seeds, agent: loc_top1 1.000 [1.000–1.000], loc_top3 1.000 [1.000–1.000], category 1.000 [1.000–1.000], joint 1.000 [1.000–1.000]

Agent by fault class (service and class): data_fault 1.000 (111/111; 0.967–1.000), infra_error 1.000 (66/66; 0.945–1.000), logic_bug 1.000 (183/183; 0.979–1.000)

Paired (joint), agent vs: agent_no_probe 84/0 p=1e-25, baseline:assertion_owner 294/0 p=6.3e-89, baseline:first_error_span 360/0 p=8.5e-109, baseline:most_error_logs 360/0 p=8.5e-109

RCA latency (ms): {'index_p50': 148.49, 'probe_p50': 1.64, 'agent_p50': 0.24, 'agent_p95': 0.44}

Reference, not re-run here: raw-log LLM RCA baseline on a local model, M4 replay ([`m4_rca_llm_local.md`](m4_rca_llm_local.md)): service and class 0.050 (8/159), top-1 service 0.057.

## Impact analysis (which journeys a change can break; config-independent)

Seeds [0, 1, 2]; mean over the change manifests, then mean [min–max] across seeds. Recall/Precision@K are exact expectations under random tie-breaking.

| Metric | impact | impact_no_process | keyword | random |
|---|---|---|---|---|
| recall@5 | 0.380 [0.380–0.380] | 0.376 [0.376–0.376] | 0.295 [0.295–0.295] | 0.162 [0.160–0.163] |
| recall@10 | 0.631 [0.631–0.631] | 0.623 [0.623–0.623] | 0.534 [0.534–0.534] | 0.323 [0.323–0.325] |
| precision@5 | 0.948 [0.948–0.948] | 0.930 [0.930–0.930] | 0.814 [0.814–0.814] | 0.501 [0.495–0.505] |
| precision@10 | 0.885 [0.885–0.885] | 0.867 [0.867–0.867] | 0.788 [0.788–0.788] | 0.501 [0.500–0.504] |
| selection_recall | 1.000 [1.000–1.000] | 1.000 [1.000–1.000] | 1.000 [1.000–1.000] | 0.682 [0.682–0.682] |
| skipped_ratio | 0.318 [0.318–0.318] | 0.318 [0.318–0.318] | 0.025 [0.025–0.025] | 0.318 [0.318–0.318] |

## Tokens, cost and Tier-2 routing (all seeds)

| | static | dom_only | hybrid_rca |
|---|---|---|---|
| runs | 1860 | 1860 | 1860 |
| grounding_decisions | 0 | 10356 | 10785 |
| routed_below_threshold | 0 | 51 | 51 |
| tier2_status | {} | {'disabled': 51} | {'ok': 51} |
| tier2_calls | 0 | 0 | 51 |
| tier2_ok | 0 | 0 | 51 |
| tier2_candidates_p50 | None | None | 2 |
| tier2_latency_ms_p50 | None | None | 5573.94 |
| tier2_seconds_total | 0.0 | 0.0 | 442.2 |
| tokens_in_total | 0 | 0 | 68646 |
| tokens_out_total | 0 | 0 | 2217 |
| tokens_in_per_run | 0.0 | 0.0 | 36.91 |
| tokens_out_per_run | 0.0 | 0.0 | 1.19 |
| rca_llm_tokens | 0 | 0 | 0 |
| paid_api_calls | 0 | 0 | 0 |
| journey_duration_ms_p50 | 739.5 | 731.56 | 734.44 |

Tokens are Tier-2 VLM tokens as reported by the serving backend; the RCA agent uses no model. `paid_api_calls` counts calls to a metered API; a local model has no per-token price, so its cost is given as compute time (`tier2_seconds_total`) on the machine below, not in dollars.

## Stability across seeds

| Config | Cells | Cells whose status differs between seeds |
|---|---|---|
| static | 620 | 0 |
| dom_only | 620 | 0 |
| hybrid_rca | 620 | 0 |

## Per fault (pooled over seeds)

| State | Label | Held-out | static | dom_only | hybrid_rca |
|---|---|---|---|---|---|
| `clean` | clean |  | {'passed': 93} | {'passed': 93} | {'passed': 93} |
| `ui.create_button_renamed` | ui_drift |  | {'error': 51} | {'passed': 51} healed by {'semantic': 51} | {'passed': 51} healed by {'semantic': 51} |
| `ui.qty_field_renamed` | ui_drift |  | {'error': 51} | {'passed': 51} healed by {'semantic': 51} | {'passed': 51} healed by {'semantic': 51} |
| `ui.confirm_moved_to_tab` | ui_drift |  | {'error': 48} | {'passed': 48} healed by {'exact+reveal': 48} | {'passed': 48} healed by {'exact+reveal': 48} |
| `ui.optional_po_field_added` | ui_drift |  | {'passed': 51} | {'passed': 51} | {'passed': 51} |
| `ui.order_render_delay` | ui_drift |  | {'error': 54} | {'passed': 54} healed by {'exact+wait': 105} | {'passed': 54} healed by {'exact+wait': 105} |
| `api.billing_tax_field_renamed` | ui_drift |  | {'error': 66} | {'passed': 66} healed by {'field_remap': 66} | {'passed': 66} healed by {'field_remap': 66} |
| `api.billing_currency_field_added` | ui_drift |  | {'passed': 66} | {'passed': 66} | {'passed': 66} |
| `ui.customer_select_relabelled` | ui_drift | yes | {'error': 51} | {'error': 51} | {'passed': 51} healed by {'vlm': 51} |
| `ui.confirm_icon_button` | ui_drift | yes | {'error': 48} | {'passed': 48} healed by {'semantic': 48} | {'passed': 48} healed by {'semantic': 48} |
| `ui.status_badge_restyled` | ui_drift | yes | {'error': 51} | {'passed': 51} healed by {'semantic': 102} | {'passed': 51} healed by {'semantic': 102} |
| `ui.form_split_into_tabs` | ui_drift | yes | {'error': 51} | {'passed': 51} healed by {'exact+reveal': 51} | {'passed': 51} healed by {'exact+reveal': 51} |
| `logic.billing_wrong_gst_rate` | logic_bug |  | {'failed': 30} | {'failed': 30} | {'failed': 30}; RCA 30/30 |
| `logic.billing_tax_truncation` | logic_bug |  | {'failed': 21} | {'failed': 21} | {'failed': 21}; RCA 21/21 |
| `logic.crm_drops_customer_email` | logic_bug |  | {'failed': 66} | {'failed': 66} | {'failed': 66}; RCA 66/66 |
| `logic.inventory_stock_not_decremented` | logic_bug |  | {'failed': 66} | {'failed': 66} | {'failed': 66}; RCA 66/66 |
| `infra.fulfillment_event_500` | infra_error |  | {'failed': 39, 'error': 27} | {'failed': 39, 'error': 27} | {'failed': 39, 'error': 27}; RCA 66/66 |
| `data.crm_invalid_tax_region` | data_fault |  | {'error': 3, 'failed': 9} | {'failed': 9, 'error': 3} | {'failed': 9, 'error': 3}; RCA 12/12 |
| `data.inventory_missing_sku` | data_fault |  | {'error': 21}; unexposed non-pass 63 | {'error': 21}; unexposed non-pass 63 | {'error': 21}; unexposed non-pass 63; RCA 84/84 |
| `data.billing_missing_tax_rate` | data_fault |  | {'failed': 9, 'error': 6} | {'failed': 9, 'error': 6} | {'failed': 9, 'error': 6}; RCA 15/15 |

Machine: x86_64, Python 3.13.18. Wall clock of the last `run_eval` invocation: 8819.2 s (a resumed run counts only its own part).
