# M2 static baseline results

Generated 2026-12-15T08:27:59+0000 at git `68bb85b-dirty` by `python -m benchmarks.run_baseline` (31 journeys; clean x3, each mutation x2; wall clock 1380.1 s).

## Aggregate

| Metric | Value |
|---|---|
| clean_pass_rate | 100.0% (93/93) |
| drift_exposed_break_rate | 69.8% (180/258) |
| drift_exposed_breaks_as_error | 180 |
| drift_exposed_breaks_as_failed | 0 |
| fault_exposed_false_pass_rate | 0.0% (0/198) |
| fault_exposed_detected_as_failed | 160 |
| fault_exposed_detected_as_error | 38 |
| clean deterministic across repeats | True |
| mutations left active after final reset | none |

## Per mutation

| Mutation | Group | Preserving | Exposed runs | Exposed status | Break / detection rate | False-pass | Collateral non-pass (unexposed) | Deterministic |
|---|---|---|---|---|---|---|---|---|
| `ui.create_button_renamed` | ui_schema_drift | True | 34 | {'error': 34} | 100.0% (34/34) | — | 0.0% (0/28) | True |
| `ui.qty_field_renamed` | ui_schema_drift | True | 34 | {'error': 34} | 100.0% (34/34) | — | 0.0% (0/28) | True |
| `ui.confirm_moved_to_tab` | ui_schema_drift | True | 32 | {'error': 32} | 100.0% (32/32) | — | 0.0% (0/30) | True |
| `ui.optional_po_field_added` | ui_schema_drift | True | 34 | {'passed': 34} | 0.0% (0/34) | — | 0.0% (0/28) | True |
| `ui.order_render_delay` | ui_schema_drift | True | 36 | {'error': 36} | 100.0% (36/36) | — | 0.0% (0/26) | True |
| `api.billing_tax_field_renamed` | ui_schema_drift | True | 44 | {'error': 44} | 100.0% (44/44) | — | 0.0% (0/18) | True |
| `api.billing_currency_field_added` | ui_schema_drift | True | 44 | {'passed': 44} | 0.0% (0/44) | — | 0.0% (0/18) | True |
| `logic.billing_wrong_gst_rate` | backend_logic | False | 20 | {'failed': 20} | 100.0% (20/20) | 0.0% (0/20) | 0.0% (0/42) | True |
| `logic.billing_tax_truncation` | backend_logic | False | 14 | {'failed': 14} | 100.0% (14/14) | 0.0% (0/14) | 0.0% (0/48) | True |
| `logic.crm_drops_customer_email` | backend_logic | False | 44 | {'failed': 44} | 100.0% (44/44) | 0.0% (0/44) | 0.0% (0/18) | True |
| `logic.inventory_stock_not_decremented` | backend_logic | False | 44 | {'failed': 44} | 100.0% (44/44) | 0.0% (0/44) | 0.0% (0/18) | True |
| `infra.fulfillment_event_500` | backend_logic | False | 44 | {'error': 18, 'failed': 26} | 100.0% (44/44) | 0.0% (0/44) | 0.0% (0/18) | True |
| `data.crm_invalid_tax_region` | data_state | False | 8 | {'error': 2, 'failed': 6} | 100.0% (8/8) | 0.0% (0/8) | 0.0% (0/54) | True |
| `data.inventory_missing_sku` | data_state | False | 14 | {'error': 14} | 100.0% (14/14) | 0.0% (0/14) | 87.5% (42/48) | True |
| `data.billing_missing_tax_rate` | data_state | False | 10 | {'error': 4, 'failed': 6} | 100.0% (10/10) | 0.0% (0/10) | 0.0% (0/52) | True |
