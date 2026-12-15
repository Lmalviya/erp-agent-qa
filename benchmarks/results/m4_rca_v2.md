# M4 RCA evaluation (mock ERP) @ `c29db6c`

Generated 2026-12-15T12:13:10+0000, config `dom_only`, 31 journeys x 19 faults, wall clock 829.1 s. Clean control: {'passed': 31}. Mutations left active after final reset: {}.

Fault runs 589, non-passing (analysed) 159 {'error': 58, 'failed': 101}; by label {'ui_drift': 39, 'logic_bug': 61, 'infra_error': 22, 'data_fault': 37}; 21 non-passing runs were not predicted by the exposure oracle. Split: {'dev': 20, 'heldout': 139}.

LLM raw-log baseline: NOT RUN - no Anthropic credentials (ant auth login, or set ANTHROPIC_API_KEY).

## All analysed runs

| method | loc top-1 | loc top-3 | category | joint | unknown | pointers | invalid | verdicts w/ invalid |
|---|---|---|---|---|---|---|---|---|
| agent | 1.000 (159/159) | 1.000 (159/159) | 1.000 (159/159) | 1.000 (159/159) | 0.000 | 486 | 0 | 0 |
| agent_no_probe | 0.956 (152/159) | 0.981 (156/159) | 0.849 (135/159) | 0.824 (131/159) | 0.019 | 452 | 0 | 0 |
| baseline:first_error_span | 0.013 (2/159) | 0.013 (2/159) | 0.201 (32/159) | 0.000 (0/159) | 0.717 | 45 | 0 | 0 |
| baseline:most_error_logs | 0.025 (4/159) | 0.025 (4/159) | 0.138 (22/159) | 0.000 (0/159) | 0.641 | 57 | 0 | 0 |
| baseline:assertion_owner | 0.409 (65/159) | 0.409 (65/159) | 0.522 (83/159) | 0.277 (44/159) | 0.226 | 123 | 0 | 0 |
| baseline:raw_log_llm | not run: no Anthropic credentials (ant auth login, or set ANTHROPIC_API_KEY) | | | | | | | |

## Held-out runs only (not seen while writing rules)

| method | loc top-1 | loc top-3 | category | joint | unknown | pointers | invalid | verdicts w/ invalid |
|---|---|---|---|---|---|---|---|---|
| agent | 1.000 (139/139) | 1.000 (139/139) | 1.000 (139/139) | 1.000 (139/139) | 0.000 | 429 | 0 | 0 |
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
| data.inventory_missing_sku | data_fault | inventory | 28 | 28 | 28 | 28 | 4 | 0 | 0 | 21 |  |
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
  "data_fault": 37
 }
}
```

## Paired test, localisation top-1 (exact McNemar)

```
{
 "first_error_span": {
  "agent_only": 157,
  "baseline_only": 0,
  "p": 1.0947644252537633e-47
 },
 "most_error_logs": {
  "agent_only": 155,
  "baseline_only": 0,
  "p": 4.3790577010150533e-47
 },
 "assertion_owner": {
  "agent_only": 94,
  "baseline_only": 0,
  "p": 1.0097419586828951e-28
 }
}
```

Latency (ms): {'agent_p50': 0.22, 'agent_p95': 0.35, 'index_p50': 148.18, 'index_p95': 170.84, 'probe_p50': 1.52, 'probe_p95': 2.6}
