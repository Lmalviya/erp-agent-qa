# Deferred & Future Work

Ideas logged here on purpose so they do not expand scope during the core milestones. Each entry has the milestone in which it was
noticed and a trigger condition for picking it up.

| Noticed | Idea | Why deferred | Pick up when |
|---|---|---|---|
| M1 | BatchSpanProcessor with an explicit cross-process flush endpoint | SimpleSpanProcessor is deterministic; the overhead is constant across compared agents | Absolute step latency becomes a headline metric (M5), or the overhead masks Tier-1/Tier-2 differences |
| M1 | Reuse httpx connections (`httpx.Client`) in `traced_request` | Part of the same latency overhead; behaviour is unaffected | Same as above |
| M1 | Real message bus (e.g. Redis Streams) for `order_confirmed` | PRODUCER/CONSUMER spans in-process are enough to model and inject async-event faults in M2 | RCA needs genuinely asynchronous timing faults (retries, lag) |
| M1 | One sandbox per worker for parallel benchmark runs | Reset is not atomic across services; runs are sequential for now | M5 benchmark wall-clock becomes a problem |
| M1 | Jaeger UI for humans browsing traces | `erp-qa trace-check --tree` covers debugging needs | A demo or screencast needs a visual trace UI |
| M1 | Multi-line orders in the console UI (the API already supports them) | The happy path needs one line | M2 golden-suite expansion needs multi-line UI journeys (likely) |
| M1 | Client-side JS rendering in the console | Server-rendered HTML keeps M1 deterministic; "render delay" drift can be injected server-side in M2 | Drift injectors need DOM mutations after load |
| M1 | Move `compute_tax_cents` into a pure module (importing `mock_erp.services.billing` in unit tests creates `var/` dirs as a side effect) | Harmless | Next time billing is touched (M2 tax mutation) |
| M2 | WebUI (Wu et al. 2023) grounding dataset adapter | ScreenSpot-Pro chosen as the external grounding benchmark; in-domain grounding is measured on our own console under drift | M3 needs web-specific (DOM-available) grounding beyond our console |
| M2 | RCAEval RE2 (multi-source, larger) | RE3-OB already provides traces + logs + metrics across 30 cases; RE2-TT is 2.8 GB | M4 needs more cases or fault types than RE3-OB provides |
| M2 | Export sandbox runs as OCEL 2.0 (orders/invoices/shipments as objects; spans as events) | Needs event timestamps from traces; it belongs with impact analysis | M3 impact agent (planned input) |
| M2 | Proxy-level infra faults (latency, packet loss, timeouts) | Code-flag faults cover the M2 categories; latency faults need a proxy layer | M4 shows the RCA agent needs timing-based faults |
| M2 | Make the 6 s render delay configurable per run | Fixed value: it exceeds the 5 s static timeout by design | M3 adaptive waits need a sweep of delays |
| M3 | Measure Tier-2 (VLM) grounding accuracy, latency and cost: on the routed drift cases and on ScreenSpot-Pro via the existing adapter | No Anthropic credentials. **Partly done in M5** with a local VLM (`m5_eval_report.md`, `m5_tier2_shadow.md`); the Claude backend is still unmeasured | Credentials are configured (`ant auth login` or `ANTHROPIC_API_KEY` on the environment) |
| M3 | Container read targets (e.g. `#orders-table` with `text_contains`) are not grounding candidates | Healing a whole region by similarity is how a check silently starts reading the wrong text | A drift mutation hits a container target |
| M3 | Per-step `settle_ms` (0.8 s) before trusting a semantic match | A fixed, conservative value; it dominates healed-step latency | Healed-step latency becomes a headline metric (M5) |
| M3 | Line-level code coverage per journey for impact analysis | Route-level traces plus a static call graph were sufficient for this SUT | Changes land in shared helpers that every route reaches |
| M3 | Export sandbox runs as OCEL 2.0 and learn the process graph from the SUT itself instead of the reference log | The reference order-management log plus an explicit route→activity map was enough for the ablation | The process signal shows a benefit worth refining |
| M4 | Run the Claude raw-log LLM RCA baseline (`erp_qa.rca.llm.RawLogLLMBaseline`) on the 159 analysed runs | No Anthropic credentials. A local Qwen2.5-7B Q4 variant was run instead (`m4_rca_llm_local.md`); the Claude variant is reported as *not run*, never simulated | Credentials are configured; re-check the M4 criterion against a frontier model |
| M4 | Local baseline with a larger open model (e.g. 14B/32B) or a GPU | 7B Q4 on 4 CPU cores already takes ~42 s per run (1.7 h for 159 runs) | A GPU or more time; if the claim needs a stronger open baseline |
| M4 | LLM narrator over the agent's validated evidence (a summary for humans, never the verdict) | The deterministic summary string is enough for the evaluation; it needs credentials | Human-facing reports (M5 README / demo) |
| M4 | RCA "drift notices" for runs that *passed* only because healing kicked in | M4 analyses non-passing runs; heals are already logged per step by the grounder | Users want a change log of UI/API contract drift |
| M4 | Payload capture in spans (request/response field presence) for hop-by-hop data-loss localisation | The missing-input warning plus the caller rule covered the catalogued fault; payload capture raises PII questions | A data-loss fault without a warning log is added |
| M4 | Master-data audit log / CDC as the production replacement for the baseline-snapshot probe | The sandbox has known-good snapshots; the probe's contribution is shown as an ablation | The agent is pointed at a non-sandbox system |
| M4 | Full BARO / RCD / CIRCA on RE1 and RE2 metrics | Metric-only RCA is outside the M4 trace/log criterion; the simple robust-z localiser is reported as is (AC@1 0.216) | Metric RCA becomes a goal, or RE2 is added |
| M4 | Category accuracy on RCAEval (cpu/mem/disk/delay/loss, code-level f1–f5) | These fault types do not map onto the QA categories without an invented mapping | A principled mapping, or a category head trained on a separate split |
| M5 | Tier 2 on ScreenSpot-Pro | ScreenSpot-Pro asks for click coordinates on professional desktop apps with no DOM, while our Tier 2 chooses among DOM candidates (set-of-marks). It would need a different protocol, and a 3B CPU model at ~1 min per high-res screenshot | A coordinate-grounding Tier 2 is wanted, or a GPU |
| M5 | Drift faults with several plausible candidates (more than 2) to stress Tier 2 in the end-to-end suite | The only fault that reaches Tier 2 offers 2 candidates; the shadow ablation covers wider candidate sets on clean pages | Tier 2 becomes a headline claim |
| M5 | Journey-parameter seeds (randomised customers/SKUs/quantities with a regenerated oracle) | Seeds currently shuffle run order only (trade-off §16) | Variance over inputs is needed, not just stability |
| M5 | Parallel sandboxes to cut the ~2.5 h suite | Sequential runs keep resets simple and latency comparable | The suite is run often (CI) |
| M5 | Fix the exposure oracle for global-invariant collateral (`data.inventory_missing_sku` breaks the stock ledger in 21 unexposed journeys per seed) | Those runs fail correctly and are reported separately; they do not enter the false-pass denominator | Exposure is used for anything beyond false-pass accounting |
| M5 | Tier-2 consistency gate (ask twice with permuted candidate numbering; accept only if both agree) and `reason` before `index` in the answer schema | FAIL-005: the local VLM answered index 0 in 37/49 decisions. Changing the prompt after seeing those 52 decisions would tune on the evaluation data | A Tier-2 backend is to be enabled; validate on decisions not in `m5_tier2_shadow` |
| M5 | A larger or GPU-served local VLM (7B+), or Claude, measured with `tier2_shadow` | The 3B CPU model is fast enough to measure but not accurate enough to use | A GPU, or credentials |
