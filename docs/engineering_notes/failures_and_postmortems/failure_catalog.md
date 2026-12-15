# Failure Catalog

| ID | Milestone | Title | Category | Root cause | Fix | Regression guard |
|---|---|---|---|---|---|---|
| [FAIL-001](FAIL-001_duplicate_server_spans.md) | M1 | Duplicate SERVER spans per request; the trace gate passed anyway | Telemetry / test-oracle gap | FastAPI 0.168 native OTel tracing plus our middleware; the gate checked only connectivity | Disable native telemetry (feature-detected); add duplicate and single-child invariants | `tests/unit/test_trace_check.py::test_duplicate_server_span_fails` |

### Environment issues (not system bugs)

| Milestone | Issue | Resolution |
|---|---|---|
| M1 | `pip install playwright` (1.66.0) expects `chromium_headless_shell-1259`, but the container ships Chromium build 1243 | `erp_qa.execution.browser.launch_browser` falls back to `ERP_QA_CHROMIUM` or `/opt/pw-browsers/chromium` |
