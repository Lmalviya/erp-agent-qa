# FAIL-001 · Every server request produced two sibling SERVER spans, and the trace gate still passed

* **Milestone:** M1 · **Severity:** High (it would have corrupted M4 RCA ground truth) · **Status:** Fixed, with a regression test
* **Found:** first inspection of `erp-qa trace-check --tree` output, 2026-12-15

## Symptom

The first happy-path run passed, and `trace-check` reported `passed: true` with 55 spans. The rendered tree showed every service
request twice:

```
[ui] GET /orders/new (62.0 ms)            <- no children
[ui] GET /orders/new (58.5 ms)            <- has the CLIENT children
  [ui] GET crm/customers (28.9 ms)
    [crm] GET /customers (5.6 ms)
    [crm] GET /customers (1.4 ms)
```

## Root cause

FastAPI **0.168.1** (installed alongside Starlette 1.7.0) ships **native OpenTelemetry instrumentation** that is enabled by default
(`FastAPI(telemetry={"tracing": True, ...})`). It extracts `traceparent` from the request on its own and creates a SERVER span. Our
explicit middleware did the same. The result was two sibling SERVER spans per request, both parented to the caller's CLIENT span.
Downstream CLIENT spans attached to whichever span was current in the endpoint (the FastAPI one), so the "ours" span had no children.

This was confirmed in isolation with an in-memory exporter: one request to `/products` produced two spans with instrumentation scopes
`mock_erp.inventory` and `fastapi`.

## Why the gate missed it (the more important failure)

The first version of `trace_check` only verified *connectivity*: a single trace, no orphans, the required service edges present.
Duplicates are perfectly connected. A check that only tests for the presence of good structure cannot catch extra structure.

## Fix

1. `mock_erp.common.telemetry.fastapi_app_kwargs()` feature-detects the `telemetry` parameter and disables native tracing, metrics, logs
   and operation spans. Our middleware remains the single, version-independent source of SERVER spans.
2. `trace_check` gained two structural invariants:
   * `duplicate_server_span_ids`: no two SERVER spans may share (parent, name, service).
   * `client_spans_without_single_server_child`: every inter-service CLIENT span has **exactly one** SERVER child.
3. Regression test: `tests/unit/test_trace_check.py::test_duplicate_server_span_fails`.

Verification: re-running `trace-check` on the *old* run id now returns `passed: false`. After the fix, every gate run has 37 spans
(down from 55) and passes.

## Related hygiene fix found in the same review

`POST /admin/reset` calls had no `traceparent`, so each one created a stray root span in the trace store. `/admin/*` is now excluded
from tracing like `/health`. After the fix, the store holds exactly one root per run (5 runs → 5 roots, all `erp-qa-runner`).

## Lessons

* **Check what must *not* be there, not only what must be.** This applies directly to M3 and M4: a false-pass metric needs negative
  controls, and RCA evidence validation must reject extra or invented span ids, not only confirm that the expected ones exist.
* Pin and record framework versions in milestone reports. Default-on telemetry in a web framework is a version-dependent behaviour change.
