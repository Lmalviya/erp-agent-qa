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
