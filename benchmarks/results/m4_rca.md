# M4 RCA evaluation (mock ERP) @ `954fa1a`

Generated 2026-12-15T11:57:20+0000, config `dom_only`, 31 journeys x 19 faults, wall clock 837.2 s. Clean control: {'passed': 31}. Mutations left active after final reset: {}.

Fault runs 589, non-passing (analysed) 159 {'error': 58, 'failed': 101}; by label {'ui_drift': 39, 'logic_bug': 61, 'infra_error': 22, 'data_fault': 37}; 21 non-passing runs were not predicted by the exposure oracle. Split: {'dev': 20, 'heldout': 139}.

LLM raw-log baseline: NOT RUN - no Anthropic credentials (ant auth login, or set ANTHROPIC_API_KEY).

## All analysed runs

| method | loc top-1 | loc top-3 | category | joint | unknown | pointers | invalid | verdicts w/ invalid |
|---|---|---|---|---|---|---|---|---|
| agent | 0.981 (156/159) | 0.981 (156/159) | 0.849 (135/159) | 0.849 (135/159) | 0.019 | 459 | 0 | 0 |
| agent_no_probe | 0.956 (152/159) | 0.981 (156/159) | 0.849 (135/159) | 0.824 (131/159) | 0.019 | 452 | 0 | 0 |
| baseline:first_error_span | 0.013 (2/159) | 0.013 (2/159) | 0.201 (32/159) | 0.000 (0/159) | 0.717 | 45 | 0 | 0 |
| baseline:most_error_logs | 0.025 (4/159) | 0.025 (4/159) | 0.138 (22/159) | 0.000 (0/159) | 0.641 | 57 | 0 | 0 |
| baseline:assertion_owner | 0.409 (65/159) | 0.409 (65/159) | 0.522 (83/159) | 0.277 (44/159) | 0.226 | 123 | 0 | 0 |
| baseline:raw_log_llm | not run: no Anthropic credentials (ant auth login, or set ANTHROPIC_API_KEY) | | | | | | | |

## Held-out runs only (not seen while writing rules)

| method | loc top-1 | loc top-3 | category | joint | unknown | pointers | invalid | verdicts w/ invalid |
|---|---|---|---|---|---|---|---|---|
| agent | 0.978 (136/139) | 0.978 (136/139) | 0.827 (115/139) | 0.827 (115/139) | 0.022 | 402 | 0 | 0 |
| agent_no_probe | 0.964 (134/139) | 0.978 (136/139) | 0.827 (115/139) | 0.813 (113/139) | 0.022 | 400 | 0 | 0 |
| baseline:first_error_span | 0.007 (1/139) | 0.007 (1/139) | 0.201 (28/139) | 0.000 (0/139) | 0.734 | 37 | 0 | 0 |
| baseline:most_error_logs | 0.014 (2/139) | 0.014 (2/139) | 0.144 (20/139) | 0.000 (0/139) | 0.647 | 49 | 0 | 0 |
| baseline:assertion_owner | 0.439 (61/139) | 0.439 (61/139) | 0.525 (73/139) | 0.288 (40/139) | 0.194 | 112 | 0 | 0 |
| baseline:raw_log_llm | not run: no Anthropic credentials (ant auth login, or set ANTHROPIC_API_KEY) | | | | | | | |

## Per fault (agent)

| fault | label | root | n | joint | loc | cat | no-probe joint | first_error_span loc | most_error_logs loc | assertion_owner loc | agent errors |
|---|---|---|---|---|---|---|---|---|---|---|---|
| api.billing_tax_field_renamed | ui_drift | billing | 22 | 22 | 22 | 22 | 22 | 0 | 0 | 22 |  |
| ui.customer_select_relabelled | ui_drift | ui | 17 | 17 | 17 | 17 | 17 | 0 | 0 | 0 |  |
| logic.billing_wrong_gst_rate | logic_bug | billing | 10 | 10 | 10 | 10 | 10 | 0 | 0 | 0 |  |
| logic.billing_tax_truncation | logic_bug | billing | 7 | 7 | 7 | 7 | 7 | 0 | 0 | 0 |  |
| logic.crm_drops_customer_email | logic_bug | crm | 22 | 22 | 22 | 22 | 22 | 1 | 0 | 0 |  |
| logic.inventory_stock_not_decremented | logic_bug | inventory | 22 | 22 | 22 | 22 | 22 | 0 | 0 | 22 |  |
| infra.fulfillment_event_500 | infra_error | fulfillment | 22 | 22 | 22 | 22 | 22 | 0 | 0 | 0 |  |
| data.crm_invalid_tax_region | data_fault | crm | 4 | 4 | 4 | 4 | 0 | 1 | 4 | 0 |  |
| data.inventory_missing_sku | data_fault | inventory | 28 | 4 | 25 | 4 | 4 | 0 | 0 | 21 | {'inventory/logic_bug': 21, 'unknown/unknown': 3} |
| data.billing_missing_tax_rate | data_fault | billing | 5 | 5 | 5 | 5 | 5 | 0 | 0 | 0 |  |

## Agent category confusion (rows = truth)

```
{
 "ui_drift": {
  "ui_drift": 39
 },
 "logic_bug": {
  "logic_bug": 61
 },
 "infra_error": {
  "infra_error": 22
 },
 "data_fault": {
  "data_fault": 13,
  "logic_bug": 21,
  "unknown": 3
 }
}
```

## Paired test, localisation top-1 (exact McNemar)

```
{
 "first_error_span": {
  "agent_only": 154,
  "baseline_only": 0,
  "p": 8.758115402030107e-47
 },
 "most_error_logs": {
  "agent_only": 152,
  "baseline_only": 0,
  "p": 3.503246160812043e-46
 },
 "assertion_owner": {
  "agent_only": 91,
  "baseline_only": 0,
  "p": 8.077935669463161e-28
 }
}
```

Latency (ms): {'agent_p50': 0.21, 'agent_p95': 0.38, 'index_p50': 149.58, 'index_p95': 168.31, 'probe_p50': 1.61, 'probe_p95': 2.03}
