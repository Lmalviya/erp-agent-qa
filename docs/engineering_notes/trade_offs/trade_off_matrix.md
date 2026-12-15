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
