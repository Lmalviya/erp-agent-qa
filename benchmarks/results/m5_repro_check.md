# M5 reproducibility check: fresh clone vs. the reported suite

Run 2026-12-15. Procedure, using only the README's commands:

1. `git clone https://github.com/Lmalviya/erp-agent-qa.git` into an empty directory (HEAD `2511371`).
2. `python -m venv .venv`, then `pip install -e ".[dev]"`, then `pytest tests/unit`: 102 passed, 3 skipped. The skipped tests need the
   optional dataset fetch.
3. `python -m mock_erp up --detach` on separate ports (`ERP_BASE_PORT=18300`, `ERP_COLLECTOR_PORT=14400`).
4. The README's quick slice: `python -m benchmarks.run_eval --seeds 0 --only ui.customer_select_relabelled ui.create_button_renamed
   logic.billing_wrong_gst_rate data.inventory_missing_sku --out repro`. Tier 2 was the same local Ollama model.

Comparison with seed 0 of `m5_eval.json` on the same (configuration, state, journey) cells:

| Check | Result |
|---|---|
| Runs compared | 465 (3 configurations × 5 states × 31 journeys) |
| Same status and same failed assertions | **465 / 465** |
| Same RCA verdict (service, category, ranking) | **38 / 38** |
| Impact Recall@5 (no OCEL data in a fresh clone, so the process graph is off) | 0.3755 (the reported `impact_no_process` is 0.3755) |
| Step latency | **Not reproduced exactly**: pooled p50 static 70.87, dom_only 60.24, hybrid_rca 64.85 ms vs 53.8–55.5 ms in the full suite |

Why the latency differs:
* The Tier-2 shadow ablation was running on the same 4 cores at the time.
* The slice's state mix differs from the full suite: 2 of its 4 faults make static runs wait for the 5 s timeout.

Compare latencies only within one run.
