# Failure Catalog

| ID | Milestone | Title | Category | Root cause | Fix | Regression guard |
|---|---|---|---|---|---|---|
| [FAIL-001](FAIL-001_duplicate_server_spans.md) | M1 | Duplicate SERVER spans per request; the trace gate passed anyway | Telemetry / test-oracle gap | FastAPI 0.168 native OTel tracing plus our middleware; the gate checked only connectivity | Disable native telemetry (feature-detected); add duplicate and single-child invariants | `tests/unit/test_trace_check.py::test_duplicate_server_span_fails` |
| [FAIL-002](FAIL-002_drift_reported_as_business_failure.md) | M2 | Behaviour-preserving drift reported as FAILED (a business bug) | Verdict semantics | Assertion evaluation exceptions collapsed "could not observe" into "observed wrong" | `inconclusive` flag; inconclusive-only gives ERROR, conclusive failure dominates | M2 baseline: 0 drift runs reported FAILED |
| — | M2 | Executor reset skipped the UI service, so UI drift flags would survive a reset | Harness bug (caught before any results) | `reset_sandbox` only reset services with a DB | Reset every service; `/admin/reset` clears mutation flags | `tests/e2e/test_m2_mutations.py::test_apply_everything_then_reset_leaves_no_residue` |

### Environment issues (not system bugs)

| Milestone | Issue | Resolution |
|---|---|---|
| M2 | Dataset hosts (huggingface.co, zenodo.org, ocel-standard.org, us.aws.cdn.hf.co) blocked by the session network policy | User approved a personal `erp-agent-qa` cloud environment allowing exactly these hosts |
| M2 | RCAEval `RE3-SS` ships header-only `traces.csv` (no spans) | Use `RE3-OB` (Online Boutique) for trace-based RCA. `RE3-SS` stays as a logs+metrics subset |
| M1 | `pip install playwright` (1.66.0) expects `chromium_headless_shell-1259`, but the container ships Chromium build 1243 | `erp_qa.execution.browser.launch_browser` falls back to `ERP_QA_CHROMIUM` or `/opt/pw-browsers/chromium` |
