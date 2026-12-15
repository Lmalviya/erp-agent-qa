# M3 impact analysis: Recall@K and skipped-test ratio

Generated 2026-12-15T11:09:03+0000 at git `9137ddb` by `python -m benchmarks.run_impact_eval` (31 journeys, 19 change manifests; random = 1000 seeds; Recall/Precision@K are exact expectations under random tie-breaking). Clean coverage runs: ['passed'].

## Mean over change manifests

| Metric | impact | impact_no_process | keyword | random |
|---|---|---|---|---|
| recall@5 | 0.3795 | 0.3755 | 0.2951 | 0.1596 |
| recall@10 | 0.6312 | 0.6231 | 0.5341 | 0.3225 |
| precision@5 | 0.9477 | 0.9299 | 0.8138 | 0.4948 |
| precision@10 | 0.8846 | 0.8667 | 0.788 | 0.4996 |
| selection_recall | 1.0 | 1.0 | 1.0 | 0.6825 |
| skipped_ratio | 0.3175 | 0.3175 | 0.0255 | 0.3175 |
| missed_relevant_total | 0 | 0 | 0 | None |
| mutations_with_full_selection_recall | 19 | 19 | 19 | 1 |

Selection = every journey with a non-zero score (the subset a CI job would run). `skipped_ratio` = 1 - selected/N; `selection_recall` = exposed journeys selected / exposed journeys.

## Per change

| Change | Relevant | impact R@5 / R@10 / sel. recall / skipped | keyword R@5 / R@10 / sel. recall / skipped | random R@5 / R@10 |
|---|---|---|---|---|
| `ui.create_button_renamed` | 17 | 0.2941 / 0.5882 / 1.0 / 0.4516 | 0.2941 / 0.5882 / 1.0 / 0.0 | 0.1586 / 0.3215 |
| `ui.qty_field_renamed` | 17 | 0.2941 / 0.5882 / 1.0 / 0.4516 | 0.2941 / 0.5882 / 1.0 / 0.0 | 0.1586 / 0.3215 |
| `ui.confirm_moved_to_tab` | 16 | 0.2778 / 0.5556 / 1.0 / 0.4194 | 0.1667 / 0.3403 / 1.0 / 0.0645 | 0.1593 / 0.3216 |
| `ui.optional_po_field_added` | 17 | 0.2941 / 0.5882 / 1.0 / 0.4516 | 0.2941 / 0.5882 / 1.0 / 0.0645 | 0.1586 / 0.3215 |
| `ui.order_render_delay` | 18 | 0.2778 / 0.5556 / 1.0 / 0.4194 | 0.2111 / 0.3778 / 1.0 / 0.0645 | 0.1598 / 0.3233 |
| `api.billing_tax_field_renamed` | 22 | 0.2273 / 0.4545 / 1.0 / 0.2903 | 0.2273 / 0.4545 / 1.0 / 0.0 | 0.1592 / 0.3206 |
| `api.billing_currency_field_added` | 22 | 0.2273 / 0.4545 / 1.0 / 0.2903 | 0.2273 / 0.4545 / 1.0 / 0.0 | 0.1592 / 0.3206 |
| `ui.customer_select_relabelled` (held-out) | 17 | 0.2941 / 0.5882 / 1.0 / 0.4516 | 0.2941 / 0.5882 / 1.0 / 0.0 | 0.1586 / 0.3215 |
| `ui.confirm_icon_button` (held-out) | 16 | 0.3125 / 0.625 / 1.0 / 0.4194 | 0.3125 / 0.625 / 1.0 / 0.0645 | 0.1593 / 0.3216 |
| `ui.status_badge_restyled` (held-out) | 17 | 0.2941 / 0.5882 / 1.0 / 0.4194 | 0.2941 / 0.5882 / 1.0 / 0.0 | 0.1586 / 0.3215 |
| `ui.form_split_into_tabs` (held-out) | 17 | 0.2941 / 0.5882 / 1.0 / 0.4516 | 0.2941 / 0.5882 / 1.0 / 0.0645 | 0.1586 / 0.3215 |
| `logic.billing_wrong_gst_rate` | 10 | 0.5 / 1.0 / 1.0 / 0.2903 | 0.5 / 0.9077 / 1.0 / 0.0 | 0.1616 / 0.3262 |
| `logic.billing_tax_truncation` | 7 | 0.2273 / 0.4545 / 1.0 / 0.2903 | 0.1905 / 0.4286 / 1.0 / 0.0 | 0.1639 / 0.326 |
| `logic.crm_drops_customer_email` | 22 | 0.2273 / 0.4545 / 1.0 / 0.129 | 0.2273 / 0.4545 / 1.0 / 0.0 | 0.1592 / 0.3206 |
| `logic.inventory_stock_not_decremented` | 22 | 0.2273 / 0.4545 / 1.0 / 0.129 | 0.1399 / 0.2972 / 1.0 / 0.0 | 0.1592 / 0.3206 |
| `infra.fulfillment_event_500` | 22 | 0.2273 / 0.4545 / 1.0 / 0.2903 | 0.2273 / 0.4545 / 1.0 / 0.0 | 0.1592 / 0.3206 |
| `data.crm_invalid_tax_region` | 4 | 1.0 / 1.0 / 1.0 / 0.0 | 1.0 / 1.0 / 1.0 / 0.0 | 0.1555 / 0.3235 |
| `data.inventory_missing_sku` | 7 | 0.7143 / 1.0 / 1.0 / 0.0968 | 0.1852 / 0.3704 / 1.0 / 0.0323 | 0.1639 / 0.326 |
| `data.billing_missing_tax_rate` | 5 | 1.0 / 1.0 / 1.0 / 0.2903 | 0.2273 / 0.4545 / 1.0 / 0.129 | 0.162 / 0.3282 |
