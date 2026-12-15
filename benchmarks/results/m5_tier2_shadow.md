# M5 ablation: Tier-2 VLM in shadow mode (clean system)

Generated 2026-12-15T19:06:58+0000 at git `2511371` by `python -m benchmarks.tier2_shadow`. Tier 2: `ollama` `huggingface.co/ggml-org/Qwen2.5-VL-3B-Instruct-GGUF:Q4_K_M`; top-8 Tier-1 candidates offered; at most 5 decisions per distinct target (the first journeys that touch it); 31 journeys; wall clock 1653.3 s. Journey outcomes (static resolver, unaffected by the shadow): {'passed': 31}.

52 grounding decisions over 11 distinct targets. Ground truth: the element the literal selector matches on the unmutated page. Tier 2 can only be right if the truth is among the offered candidates.

| Metric | Value |
|---|---|
| Truth among offered candidates | 0.962 (50/52; 0.870–0.989) |
| Tier-1 top candidate correct | 0.962 (50/52; 0.870–0.989) |
| **Tier-2 VLM correct** | 0.288 (15/52; 0.183–0.423) |
| **Tier-2 VLM wrong pick** (would mis-ground if trusted) | 0.654 (34/52; 0.518–0.768) |
| Tier-2 answer status | {'ok': 49, 'rejected': 3} |
| Decisions with more than one candidate: Tier-1 correct / VLM correct / VLM wrong | 40 / 5 / 34 of 42 |
| Position bias: answers naming candidate index 0 (lowest DOM index) | 37 of 49; correct answers at index 0: 15 of 15 |
| Decisions Tier 1 would route to Tier 2 (confidence < τ) | 7 |
| On those: Tier-1 top correct / VLM correct / VLM wrong | 0.714 (5/7; 0.359–0.918) / 0.000 (0/7; 0.000–0.354) / 1.000 (7/7; 0.646–1.000) |
| VLM latency p50 / p95 (ms) | 44621.18 / 59666.45 |
| Tokens per call p50 in / out | 1359 / 49 |
| Tokens total in / out | 71872 / 2563 |

## Per target

| Selector | Kind | Purpose | n | offered p50 | Tier-1 correct | VLM correct | VLM wrong | VLM status |
|---|---|---|---|---|---|---|---|---|
| `#confirm-order-btn` | click | action | 5 | 3 | 5 | 0 | 5 | {'ok': 5} |
| `#create-order-btn` | click | action | 5 | 3 | 5 | 0 | 5 | {'ok': 5} |
| `#order-id` | read | action | 5 | 8 | 5 | 0 | 5 | {'ok': 5} |
| `#order-status` | read | assertion | 5 | 8 | 5 | 0 | 2 | {'ok': 2, 'rejected': 3} |
| `#order-tax` | read | assertion | 5 | 8 | 5 | 0 | 5 | {'ok': 5} |
| `#order-total` | read | assertion | 5 | 8 | 5 | 0 | 5 | {'ok': 5} |
| `#sku-select` | select | action | 5 | 2 | 5 | 0 | 5 | {'ok': 5} |
| `#orders-table` | read | assertion | 2 | 5 | 0 | 0 | 2 | {'ok': 2} |
| `#customer-select` | select | action | 5 | 2 | 5 | 5 | 0 | {'ok': 5} |
| `#page-title` | read | assertion | 5 | 1 | 5 | 5 | 0 | {'ok': 5} |
| `#qty-input` | fill | action | 5 | 1 | 5 | 5 | 0 | {'ok': 5} |
