# M3 evaluation: static vs DOM-only vs hybrid

Generated 2026-12-15T11:04:43+0000 at git `cedcebc` by `python -m benchmarks.run_m3_eval` (31 journeys; clean x2, each mutation x1; Tier-1 threshold 0.5; hybrid scope: drift; wall clock 2659.1 s). Contract calibration on clean suite: {'passed': 31}.

## Outcomes

| Metric | static | dom_only | hybrid |
|---|---|---|---|
| clean_pass | 100.0% (62/62; 95% CI 94.2–100.0) | 100.0% (62/62; 95% CI 94.2–100.0) | 100.0% (62/62; 95% CI 94.2–100.0) |
| drift_exposed_pass (heal success) | 30.2% (39/129; 95% CI 23.0–38.6) | 100.0% (129/129; 95% CI 97.1–100.0) | 100.0% (129/129; 95% CI 97.1–100.0) |
| heldout_drift_exposed_pass | 0.0% (0/67; 95% CI 0.0–5.4) | 74.6% (50/67; 95% CI 63.1–83.5) | 74.6% (50/67; 95% CI 63.1–83.5) |
| drift_unexposed_pass | 100.0% (145/145; 95% CI 97.4–100.0) | 100.0% (145/145; 95% CI 97.4–100.0) | 100.0% (145/145; 95% CI 97.4–100.0) |
| fault_exposed_false_pass | 0.0% (0/99; 95% CI 0.0–3.7) | 0.0% (0/99; 95% CI 0.0–3.7) | n/a |
| logic_bug_exposed_false_pass | 0.0% (0/61; 95% CI 0.0–5.9) | 0.0% (0/61; 95% CI 0.0–5.9) | n/a |
| fault_exposed_status | {'failed': 80, 'error': 19} | {'failed': 80, 'error': 19} | not run |

## Paired comparison vs static (exact McNemar)

| Comparison | Pairs | Healed only by config | Passed only by static | p |
|---|---|---|---|---|
| dom_only:drift_exposed | 129 | 90 | 0 | 1.62e-27 |
| dom_only:heldout_drift_exposed | 67 | 50 | 0 | 1.78e-15 |
| hybrid:drift_exposed | 129 | 90 | 0 | 1.62e-27 |
| hybrid:heldout_drift_exposed | 67 | 50 | 0 | 1.78e-15 |

## Routing and latency

| Metric | static | dom_only | hybrid |
|---|---|---|---|
| decisions | 0 | 3632 | 2219 |
| by_tier | {} | {'tier1': 3615, 'unresolved': 17} | {'tier1': 2202, 'unresolved': 17} |
| by_method | {} | {'exact': 3441, 'semantic': 84, 'exact+reveal': 33, 'exact+wait': 35, 'field_remap': 22, 'unresolved': 17} | {'exact': 2028, 'semantic': 84, 'exact+reveal': 33, 'exact+wait': 35, 'field_remap': 22, 'unresolved': 17} |
| tier2_status | {} | {'not_needed': 3615, 'disabled': 17} | {'not_needed': 2202, 'unavailable': 17} |
| routed_below_threshold | 0 | 17 | 17 |
| tier2_calls_executed | 0 | 0 | 0 |
| tier1_latency_ms_p50 | None | 4.76 | 5.19 |
| tier1_latency_ms_p95 | None | 37.01 | 845.18 |
| exact_latency_ms_p50 | None | 4.63 | 4.94 |
| semantic_latency_ms_p50 | None | 845.21 | 855.32 |
| semantic_latency_ms_p95 | None | 888.03 | 890.91 |
| tier2_latency_ms_p50 | None | None | None |
| tier2_tokens_in | 0 | 0 | 0 |
| tier2_tokens_out | 0 | 0 | 0 |
| step_latency_ms all_p50 | 54.57 | 53.04 | 60.18 |
| step_latency_ms all_p95 | 267.72 | 264.58 | 295.46 |
| step_latency_ms clean_p50 | 54.1 | 44.26 | 53.79 |
| step_latency_ms clean_p95 | 246.78 | 225.35 | 260.67 |
| journey_duration_ms_clean_p50 | 710.36 | 606.68 | 748.82 |

## Per mutation (exposed runs)

| Mutation | Label | Held-out | static | dom_only | hybrid |
|---|---|---|---|---|---|
| `ui.create_button_renamed` | ui_drift |  | {'error': 17} | {'passed': 17} via {'semantic': 17} | {'passed': 17} via {'semantic': 17} |
| `ui.qty_field_renamed` | ui_drift |  | {'error': 17} | {'passed': 17} via {'semantic': 17} | {'passed': 17} via {'semantic': 17} |
| `ui.confirm_moved_to_tab` | ui_drift |  | {'error': 16} | {'passed': 16} via {'exact+reveal': 16} | {'passed': 16} via {'exact+reveal': 16} |
| `ui.optional_po_field_added` | ui_drift |  | {'passed': 17} | {'passed': 17} | {'passed': 17} |
| `ui.order_render_delay` | ui_drift |  | {'error': 18} | {'passed': 18} via {'exact+wait': 35} | {'passed': 18} via {'exact+wait': 35} |
| `api.billing_tax_field_renamed` | ui_drift |  | {'error': 22} | {'passed': 22} via {'field_remap': 22} | {'passed': 22} via {'field_remap': 22} |
| `api.billing_currency_field_added` | ui_drift |  | {'passed': 22} | {'passed': 22} | {'passed': 22} |
| `ui.customer_select_relabelled` | ui_drift | yes | {'error': 17} | {'error': 17} via {'unresolved': 17} | {'error': 17} via {'unresolved': 17} |
| `ui.confirm_icon_button` | ui_drift | yes | {'error': 16} | {'passed': 16} via {'semantic': 16} | {'passed': 16} via {'semantic': 16} |
| `ui.status_badge_restyled` | ui_drift | yes | {'error': 17} | {'passed': 17} via {'semantic': 34} | {'passed': 17} via {'semantic': 34} |
| `ui.form_split_into_tabs` | ui_drift | yes | {'error': 17} | {'passed': 17} via {'exact+reveal': 17} | {'passed': 17} via {'exact+reveal': 17} |
| `logic.billing_wrong_gst_rate` | logic_bug |  | {'failed': 10} | {'failed': 10} | not run |
| `logic.billing_tax_truncation` | logic_bug |  | {'failed': 7} | {'failed': 7} | not run |
| `logic.crm_drops_customer_email` | logic_bug |  | {'failed': 22} | {'failed': 22} | not run |
| `logic.inventory_stock_not_decremented` | logic_bug |  | {'failed': 22} | {'failed': 22} | not run |
| `infra.fulfillment_event_500` | infra_error |  | {'error': 9, 'failed': 13} | {'error': 9, 'failed': 13} | not run |
| `data.crm_invalid_tax_region` | data_fault |  | {'error': 1, 'failed': 3} | {'error': 1, 'failed': 3} | not run |
| `data.inventory_missing_sku` | data_fault |  | {'error': 7}; unexposed non-pass 21 | {'error': 7}; unexposed non-pass 21 | not run |
| `data.billing_missing_tax_rate` | data_fault |  | {'error': 2, 'failed': 3} | {'error': 2, 'failed': 3} | not run |

Mutations left active after final reset: none

