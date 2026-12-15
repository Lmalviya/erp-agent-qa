# Trade-off Matrix

Options that were considered, with the chosen one in **bold**. "Measured" means measured in this repo. Everything else is a qualitative
judgement and labelled as such.

## 1. SUT state reset (M1)

| Option | Reset cost | Determinism (ids, counters) | Complexity | Notes |
|---|---|---|---|---|
| **SQLite backup-API restore from a baseline snapshot** | **1.5–2.1 ms/service server-side (measured)** | **Full: sqlite_sequence restored** | Low | Chosen |
| `DELETE FROM` + re-seed | Not measured | Needs manual `sqlite_sequence` reset; easy to forget a table | Medium | Error-prone as the schema grows |
| Restart processes on fresh DB files | Seconds (qualitative: the stack boot is about 2–3 s) | Full | Low | Too slow for hundreds of runs |
| Transaction rollback per test | Near zero | Breaks: the saga commits across 4 processes | High | Not possible with database-per-service |

## 2. Telemetry backend (M1)

| Option | Query by run_id | Dependencies | Swap-ability |
|---|---|---|---|
| **Local OTLP/HTTP collector + SQLite index** | **Yes (indexed column)** | **None beyond the OTel SDK** | **Wire-compatible with the OTel Collector** |
| Jaeger all-in-one | Tag search, but needs a separate binary or Docker | Docker | High |
| Spans to a JSONL file | grep or scan | None | Low (not OTLP) |

## 3. Span export mode (M1)

| Option | Trace available when the step returns? | Per-hop overhead |
|---|---|---|
| **SimpleSpanProcessor** | **Yes** | **Measured: the client span is about 20–27 ms where the matching server span is 1–2 ms (UI→CRM `GET /customers`: 20.2 ms vs 1.4 ms)** |
| BatchSpanProcessor | Only after a flush on every process (racy) | Lower (not measured) |

Revisit when M3 measures step latencies: the overhead is constant across compared agents but inflates absolute numbers.

## 4. Context propagation (M1)

| Option | Explicitness | Version risk | Outcome |
|---|---|---|---|
| **Manual middleware + `traced_request`** | **High** | **Low** | Chosen |
| `opentelemetry-instrumentation-fastapi/httpx` | Medium | Medium | Not installed (extra deps) |
| FastAPI ≥0.16x native telemetry | Low (implicit) | High: produced duplicate spans together with our middleware (FAIL-001) | Disabled through `telemetry={...: False}` |

## 5. Journey format (M1)

| Option | Reviewable by non-devs | Typed validation | Notes |
|---|---|---|---|
| **YAML validated by Pydantic (`extra="forbid"`)** | **Yes** | **Yes, at load time** | Typos in field names fail fast |
| Python test functions | No | Partly | Harder to mutate or rank programmatically in M3 |
| Gherkin | Yes | No | Needs a step-definition layer that duplicates the action schema |

## 6. Fault-injection mechanism (M2)

| Option | Reversible | Realism | Isolation of ground truth | Outcome |
|---|---|---|---|---|
| **In-process flags at named hooks + registered data SQL** | **Yes, plus reset clears everything** | **Medium-high: exercises real code paths, spans and logs** | **High: registry routed to `root_service`** | Chosen |
| Patching source files / restarting services | Slow (process restart) | High | Medium | Too slow for ~1k runs |
| Proxy-level response rewriting (e.g. toxiproxy-style) | Yes | Good for infra/latency, poor for business logic | Medium | Deferred: useful for infra faults only |
| Monkeypatching from the test harness | Yes | Low: the harness would need to share a process with the service | Low | Breaks process isolation |

## 7. Dataset ingestion (M2)

| Option | Disk | Reproducibility | Outcome |
|---|---|---|---|
| **Read RCAEval cases straight from the zip; pinned SHA-256; data gitignored** | **~360 MB for 3 archives** | **Checksums in `benchmarks/datasets/fetch.py`** | Chosen |
| Extract everything | Several GB for RE2 | Same | Wasteful; RE2-TT alone is 2.8 GB zipped |
| Commit small subsets to the repo | Small | High | Avoided: third-party data, licences vary |
| pandas for CSV | — | — | Not added as a dependency; stdlib `csv` streams rows |

## 8. Element grounding strategy (M3)

| Option | Determinism | Cost per step | Failure mode | Outcome |
|---|---|---|---|---|
| **Tiered: exact → reveal/wait → DOM+a11y scoring → VLM below τ** | **Tier 1 fully deterministic; Tier 2 only below τ** | **~5 ms exact; ~0.85 s semantic (settle wait); VLM call only when routed** | Ties route to Tier 2 or ERROR rather than a guess | Chosen ([ADR-002](../decisions/ADR-002_hybrid_grounding_routing.md)) |
| VLM on every step | Non-deterministic | Model latency + tokens on every step | Pixel clicks not checkable against DOM | Rejected |
| Self-healing locators by attribute similarity only (id/class edit distance) | Deterministic | Low | `#create-order-btn → #submit-order-btn` is close, `#customer-select → #client-picker` is not; no semantics | Subsumed: identifier words are one of four Tier-1 signals |
| Accessibility tree via CDP `Accessibility.getFullAXTree` | Deterministic | Higher, browser-specific | Same scoring problem; more plumbing | Deferred: labels/roles computed in-page cover the console |

## 9. Confidence threshold selection (M3)

| Option | Leakage risk | Outcome |
|---|---|---|
| **Clean-page shadow calibration (literal selector = ground truth), τ in the zero-wrong-accept plateau** | **None: no drift data seen** | Chosen: τ = 0.5 (plateau 0.30–0.55) |
| Tune τ on the drift mutations being reported | High: the reported heal rate would be fitted | Rejected |
| Hand-picked τ | Unjustified | Rejected |

## 10. API schema-drift healing (M3)

| Option | False-heal risk | Outcome |
|---|---|---|
| **Learned last-known-good contract; remap only to a unique new key of the same JSON type; strict comparison after** | **Low: ambiguity stays inconclusive** | Chosen |
| Fuzzy key-name similarity | `tax_amt → gst_total` is not similar; `total → subtotal` is (wrong) | Rejected |
| Ask an LLM which field "means" tax | Moves a correctness-adjacent decision to an LLM | Rejected (rule 2) |

## 11. Impact-analysis signals (M3)

| Signal | Source | Cost | Outcome |
|---|---|---|---|
| **Changed function → routes (static call graph) ∩ routes hit in clean traces** | **AST of SUT source + collector spans** | **One clean suite run** | Chosen (main signal) |
| **Changed template → rendering routes; changed element ids ∩ journey selectors** | **AST (TemplateResponse) + render diff** | Negligible | Chosen |
| **Changed data keys ∩ keys the journey references (one hop of enrichment)** | **Clean baseline snapshots (read-only)** | Negligible | Chosen |
| OCEL directly-follows propagation | Real OCEL 2.0 order-management log | One-time DFG build | Kept as an ablation: measured separately (`impact` vs `impact_no_process`) |
| Keyword overlap manifest ↔ journey text | — | — | Baseline only |
| Coverage from code instrumentation (line coverage per journey) | coverage.py in every service | Restart services under coverage; slower runs | Deferred: route-level traces were enough for this SUT |

## 12. RCA decision procedure (M4)

| Option | Explainability | Hallucination risk | Outcome |
|---|---|---|---|
| **Deterministic signals with weights (origin error, master-data probe, silent input loss, check ownership, drift), each carrying its evidence pointers** | **Every rank traces back to listed pointers** | **None by construction; still measured (0 invalid pointers)** | Chosen |
| LLM reads spans + logs and writes the verdict | Free-text reasoning | Can cite ids that do not exist; must be validated | Kept as the *baseline* (raw-log LLM; not run without credentials) |
| Learned classifier over span/log features | Opaque | Low | Rejected: 19 faults is far too few to train on, and a classifier is easy to overfit to them |
| Graph-centrality RCA (PageRank / random walk on the call graph) | Medium | None | Not implemented for the mock ERP: with 5 services in a near-linear call graph, the structure alone separates little (reasoning, not measured). The callee-attribution idea is used for RCAEval |

## 13. Separating error surface from root cause (M4)

| Option | What it resolves | Cost | Outcome |
|---|---|---|---|
| **Origin error span (an error span with no erroring descendant)** | **crm 502 → fulfillment crash; crm 422 → inventory 404** | **Free (span tree)** | Chosen |
| **Reference-data diff against the baseline snapshot, used only when it mentions a key the failure is about** | **Wrong CRM region vs. missing billing rate (identical traces)** | **~2 ms per run (read-only SQLite)** | Chosen; reported as an ablation (`agent_no_probe`) because production would need an audit log or CDC instead |
| **Missing-input warning in a *successful* request → blame the caller** | **CRM dropping the email (fulfillment only warns)** | Free | Chosen |
| Capture request/response payloads in spans and diff them against contracts | Pinpoints the bad field at each hop | Payload capture in every service, plus PII concerns | Deferred |
| **Callee named in a client span's operation (RCAEval)** | **A crashed callee that emits no spans** | Free | Chosen for RCAEval (`traces_no_callee` ablation: AC@1 0.58 → 0.00) |

## 14. RCAEval localisation (M4)

| Option | Data needed | Outcome |
|---|---|---|
| **Trace errors (callee-attributed) + latency shift, fused with log novelty / mentions / volume drop** | **traces.csv + logs.csv (RE3-OB)** | Chosen (primary for RE3-OB) |
| **Log novelty / mentions / volume drop only** | **logs.csv (RE3-SS)** | Chosen (primary for RE3-SS) |
| **BARO-style robust z over metrics** | **metrics only (RE1-OB)** | Chosen as the only option for RE1-OB; weak at AC@1 (see M4 report) |
| Full BARO (Bayesian online change-point detection plus robust scoring), RCD, CIRCA | Metrics | Deferred: the M4 exit criterion targets trace/log RCA. Metric-only RCA is reported as a reference point, not optimised |
| Tune weights on RCAEval labels | — | Rejected: no separate tuning split would remain; formulas fixed a priori and dev cases reported separately |

## 15. Model backend for Tier 2 and the LLM baseline (M4–M5)

| Option | Accuracy / capability | Latency (measured here) | Cost | Outcome |
|---|---|---|---|---|
| Claude (`claude-opus-5-5`) via the Anthropic API | Frontier | Not measured | Metered per token | Implemented; **never run** (no credentials). Selected with `--tier2 claude` |
| **Local open-weights VLM via Ollama (Qwen2.5-VL-3B Q4_K_M, CPU)** | **Shadow: 15/52 correct, 34/52 wrong; strong position bias (FAIL-005)** | ~55–60 s per new screenshot on 4 cores; ~5.6 s when Ollama's prompt cache hits (M5 p50) | No metered cost; CPU time | Used for the M5 measurements (same prompt, schema and validation as Claude). **Not fit for use as Tier 2**: it should stay off, or behind a consistency gate |
| Local LLM for the raw-log RCA baseline (Qwen2.5-7B Q4_K_M) | Weak baseline; joint 0.050 | p50 42 s per run | CPU time | Chosen for M4's criterion. The weaker claim is stated in the M4 report |
| Skip Tier 2 entirely (DOM-only) | Heals 0.913 of all drift | — | 0 | Kept as configuration (b). Hybrid adds +51 heals on one held-out fault |

## 16. What a benchmark "seed" means (M5)

| Option | What it measures | Cost | Outcome |
|---|---|---|---|
| **Seed = run order (configurations and (state, journey) shuffled) + impact random baseline** | Order dependence, state leakage between runs, timing flakiness | 3× runtime | **Chosen.** Result: 0/620 cells per configuration changed status |
| Seed = randomised journey parameters (customers, SKUs, quantities) | Generalisation over inputs | Regenerating the golden oracle per seed; new ground truth per seed | Deferred: needs the oracle generator to be seed-driven and re-verified |
| Seed = sampling temperature of the models | Model variance | Cheap | Rejected: greedy decoding (temperature 0) is the deployed setting; verdicts never depend on the model |
| Seed = injected timing jitter in the mock ERP | Robustness to latency | Needs a proxy layer | Deferred (with M2's proxy-level faults) |
