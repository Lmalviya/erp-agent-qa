# M4 raw-log LLM baseline on a local model @ `897f9ba`

Model `huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF:Q4_K_M` via ollama (CPU), decoding {'temperature': 0, 'seed': 0, 'num_ctx': 8192, 'num_predict': 768}. Replays the 159 non-passing runs of `m4_rca_v2.json` (agent verdicts @ `c29db6c`) - identical runs, paired comparison. The LLM sees only the runs' raw JSONL log lines (same prompt and answer schema as the Claude variant).

LLM answer status: {'error': 1, 'ok': 158}; latency per run p50 41.98 s, p95 54.37 s, total 6029.4 s; tokens p50 in/out 1083/86.

## All runs

| method | loc top-1 | category | joint | unknown | pointers | invalid | verdicts w/ invalid |
|---|---|---|---|---|---|---|---|
| agent | 1.000 (159/159) | 1.000 (159/159) | 1.000 (159/159) | 0.000 | 486 | 0 | 0 |
| agent_no_probe | 0.956 (152/159) | 0.849 (135/159) | 0.824 (131/159) | 0.019 | 452 | 0 | 0 |
| baseline:assertion_owner | 0.409 (65/159) | 0.522 (83/159) | 0.277 (44/159) | 0.226 | 123 | 0 | 0 |
| baseline:raw_log_llm_local | 0.057 (9/159) | 0.214 (34/159) | 0.050 (8/159) | 0.585 | 76 | 2 | 2 |

## Held-out runs

| method | loc top-1 | category | joint | unknown | pointers | invalid | verdicts w/ invalid |
|---|---|---|---|---|---|---|---|
| agent | 1.000 (139/139) | 1.000 (139/139) | 1.000 (139/139) | 0.000 | 429 | 0 | 0 |
| agent_no_probe | 0.964 (134/139) | 0.827 (115/139) | 0.813 (113/139) | 0.022 | 400 | 0 | 0 |
| baseline:raw_log_llm_local | 0.050 (7/139) | 0.201 (28/139) | 0.043 (6/139) | 0.597 | 65 | 2 | 2 |

## Paired exact McNemar (agent vs local LLM)

```
{
 "agent:loc_top1": {
  "agent_only": 150,
  "llm_only": 0,
  "p": 1.401298464324817e-45
 },
 "agent:joint": {
  "agent_only": 151,
  "llm_only": 0,
  "p": 7.006492321624085e-46
 },
 "agent_no_probe:loc_top1": {
  "agent_only": 143,
  "llm_only": 0,
  "p": 1.793662034335766e-43
 },
 "agent_no_probe:joint": {
  "agent_only": 126,
  "llm_only": 3,
  "p": 1.0517441830394712e-33
 }
}
```

## Per fault

| fault | label | root | n | agent joint | LLM joint | LLM loc | LLM answers |
|---|---|---|---|---|---|---|---|
| api.billing_tax_field_renamed | ui_drift | billing | 22 | 22 | 0 | 1 | {'fulfillment/infra_error': 2, 'unknown/unknown': 19, 'billing/unknown': 1} |
| ui.customer_select_relabelled | ui_drift | ui | 17 | 17 | 0 | 0 | {'unknown/unknown': 17} |
| logic.billing_wrong_gst_rate | logic_bug | billing | 10 | 10 | 0 | 0 | {'unknown/unknown': 10} |
| logic.billing_tax_truncation | logic_bug | billing | 7 | 7 | 0 | 0 | {'unknown/unknown': 7} |
| logic.crm_drops_customer_email | logic_bug | crm | 22 | 22 | 0 | 0 | {'fulfillment/infra_error': 13, 'fulfillment/unknown': 9} |
| logic.inventory_stock_not_decremented | logic_bug | inventory | 22 | 22 | 0 | 0 | {'fulfillment/infra_error': 2, 'unknown/unknown': 18, 'fulfillment/unknown': 1, 'billing/unknown': 1} |
| infra.fulfillment_event_500 | infra_error | fulfillment | 22 | 22 | 0 | 0 | {'inventory/infra_error': 19, 'crm/infra_error': 3} |
| data.crm_invalid_tax_region | data_fault | crm | 4 | 4 | 0 | 0 | {'billing/data_fault': 4} |
| data.inventory_missing_sku | data_fault | inventory | 28 | 28 | 3 | 3 | {'unknown/unknown': 22, 'inventory/data_fault': 3, 'fulfillment/unknown': 2, 'ui/unknown': 1} |
| data.billing_missing_tax_rate | data_fault | billing | 5 | 5 | 5 | 5 | {'billing/data_fault': 5} |
