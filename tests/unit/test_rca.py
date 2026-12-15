"""Unit tests for the M4 RCA trace index, agent, baselines and evidence validator (no stack needed)."""
from __future__ import annotations

import json
import sqlite3

import pytest

from erp_qa.core.sandbox import Sandbox, ServiceInfo
from erp_qa.core.schemas import (
    AssertionResult,
    EvidencePointer,
    GroundingRecord,
    Journey,
    JourneyRunResult,
    RCAVerdict,
    StepResult,
    TelemetrySpan,
    Verdict,
)
from erp_qa.rca.baselines import BASELINES
from erp_qa.rca.evidence import invalid_evidence
from erp_qa.rca.llm import RawLogLLMBaseline
from erp_qa.rca.rca_agent import RCAAgent, RCAContext
from erp_qa.rca.refdata import ReferenceDataProbe, RowDiff
from erp_qa.telemetry.otel_client import LogRecord, LogStore, TraceIndex

TRACE = "a" * 32
_n = iter(range(1, 10_000))


def sid() -> str:
    return f"{next(_n):016x}"


def span(service, name, kind="SERVER", parent=None, status="UNSET", http=None, exc=None, step="s1", start=None,
         sid_=None):
    attrs = {"http.response.status_code": http} if http is not None else {}
    ev = [{"name": "exception", "attributes": {"exception.message": exc}}] if exc else []
    i = next(_n)
    return TelemetrySpan(trace_id=TRACE, span_id=sid_ or f"{i:016x}", parent_span_id=parent, name=name,
                         service=service, kind=kind, start_ns=start or i, end_ns=(start or i) + 10,
                         status_code=status, status_message=exc, attributes=attrs, events=ev, run_id="r1",
                         step_id=step)


def log(service, n, level, msg, sp, **fields):
    raw = json.dumps({"service": service, "level": level, "message": msg, "trace_id": TRACE,
                      "span_id": sp.span_id, "qa.run_id": "r1", "fields": fields})
    return LogRecord(ref=f"log:{service}:{n}", service=service, line_no=n, level=level, message=msg,
                     trace_id=TRACE, span_id=sp.span_id, fields=fields, raw=raw)


def result(step_status=Verdict.ERROR, error=None, assertions=(), grounding=(), status=Verdict.ERROR):
    return JourneyRunResult(run_id="r1", journey_id="j1", status=status, trace_id=TRACE, started_at=0,
                            duration_ms=1, steps=[StepResult(step_id="s1", status=step_status, latency_ms=1,
                                                             error=error, assertions=list(assertions),
                                                             grounding=list(grounding))])


JOURNEY = Journey.model_validate({
    "journey_id": "j1", "title": "t", "services": ["crm"], "steps": [{"step_id": "s1", "description": "d", "action": {
        "type": "api", "service": "crm", "method": "POST", "path": "/orders"}}],
    "final_assertions": [
        {"type": "db", "id": "notif", "service": "fulfillment", "sql": "SELECT 1", "expect_row_count": 1},
        {"type": "db", "id": "inv", "service": "billing", "sql": "SELECT 1", "expect_row_count": 1},
        {"type": "invariant", "id": "tax", "name": "tax_matches_rate_table"},
        {"type": "api", "id": "tax_api", "service": "billing", "path": "/x", "json_path": "a", "expected": 1},
    ]})


def confirm_chain(origin_service, origin_http=None, origin_exc=None):
    """runner -> crm SERVER (502) -> crm CLIENT -> <origin> SERVER."""
    root = span("erp-qa-runner", "qa.step s1", kind="INTERNAL", status="ERROR")
    crm = span("erp-crm", "POST /orders/{order_id}/confirm", parent=root.span_id, status="ERROR", http=502)
    cli = span("erp-crm", f"POST {origin_service}", kind="CLIENT", parent=crm.span_id,
               status="ERROR" if (origin_http or 500) >= 500 else "UNSET", http=origin_http or 500)
    org = span(f"erp-{origin_service}", "POST /x", parent=cli.span_id,
               status="ERROR" if origin_exc or (origin_http or 500) >= 500 else "UNSET", http=origin_http,
               exc=origin_exc)
    return [root, crm, cli, org], org


# ------------------------------------------------------------------ trace index
def test_origin_error_is_deepest_error_not_the_propagating_caller():
    spans, org = confirm_chain("fulfillment", origin_exc="RuntimeError: consumer crashed")
    idx = TraceIndex("r1", spans)
    assert [s.span_id for s in idx.origin_error_spans()] == [org.span_id]
    assert idx.caller_service(org) == "crm"


def test_runner_spans_are_not_system_errors():
    root = span("erp-qa-runner", "qa.step s1", kind="INTERNAL", status="ERROR", exc="GroundingError")
    assert TraceIndex("r1", [root]).error_spans() == []


def test_logstore_refs_are_line_numbers_and_filter_by_run(tmp_path):
    p = tmp_path / "billing.jsonl"
    lines = [{"level": "INFO", "message": "boot"},
             {"level": "WARNING", "message": "w1", "qa.run_id": "r1", "span_id": "1" * 16},
             {"level": "INFO", "message": "other", "qa.run_id": "r2"}]
    p.write_text("".join(json.dumps(x) + "\n" for x in lines))
    store = LogStore({"billing": p})
    got = store.for_run("r1")
    assert [(g.ref, g.message) for g in got] == [("log:billing:2", "w1")]
    with open(p, "a") as fh:                              # incremental tail
        fh.write(json.dumps({"level": "ERROR", "message": "e2", "qa.run_id": "r1"}) + "\n")
    assert [g.ref for g in store.for_run("r1")] == ["log:billing:2", "log:billing:4"]
    assert json.loads(store.read_line("log:billing:4"))["message"] == "e2"


# ------------------------------------------------------------------ agent rules
def test_infra_error_localised_to_crashing_service_not_502_surface():
    spans, org = confirm_chain("fulfillment", origin_exc="RuntimeError: consumer crashed")
    lg = log("crm", 7, "ERROR", "order confirmation failed", spans[1])
    v, ctx = RCAAgent().analyse(result(error="expected 200, got 502"), TraceIndex("r1", spans, [lg]), JOURNEY,
                                diffs=[])
    assert (v.suspected_service, v.fault_category) == ("fulfillment", "infra_error")
    assert v.ranked_services[:2] == ["fulfillment", "crm"]
    assert any(e.kind == "span" and e.ref == org.span_id for e in v.evidence)
    assert invalid_evidence(v, ctx) == []


def _tax_region_run():
    spans, org = confirm_chain("billing", origin_http=422)
    lg = log("billing", 3, "WARNING", "invoice rejected: unknown tax region", org, region="IN-XX", order_id=1)
    res = result(error="POST /orders/1/confirm: expected HTTP 200, got 502: billing: unknown tax region IN-XX")
    return TraceIndex("r1", spans, [lg]), res


def test_4xx_without_master_data_change_blames_the_rejecting_service():
    idx, res = _tax_region_run()
    v, _ = RCAAgent().analyse(res, idx, JOURNEY, diffs=[])
    assert (v.suspected_service, v.fault_category) == ("billing", "data_fault")


def test_master_data_changed_to_the_rejected_key_moves_blame_to_its_owner():
    idx, res = _tax_region_run()
    d = RowDiff("crm", "customers", "C002", "changed", "tax_region", "IN-MH", "IN-XX")
    unrelated = RowDiff("inventory", "products", "SKU-1001", "changed", "stock_on_hand", 50, 48)
    v, ctx = RCAAgent().analyse(res, idx, JOURNEY, diffs=[d, unrelated])
    assert (v.suspected_service, v.fault_category) == ("crm", "data_fault")
    assert any(e.kind == "db_diff" and e.ref == d.ref for e in v.evidence)
    assert "inventory" not in v.ranked_services
    assert invalid_evidence(v, ctx) == []


def test_deleted_reference_row_blames_its_owner():
    idx, res = _tax_region_run()
    d = RowDiff("billing", "tax_rates", "IN-XX", "deleted")
    v, _ = RCAAgent().analyse(res, idx, JOURNEY, diffs=[d])
    assert v.suspected_service == "billing"


def test_silent_missing_input_blames_the_caller_that_sent_it():
    root = span("erp-qa-runner", "qa.journey", kind="INTERNAL")
    crm = span("erp-crm", "POST /orders/{order_id}/confirm", parent=root.span_id, http=200)
    cli = span("erp-crm", "POST fulfillment", kind="CLIENT", parent=crm.span_id, http=201)
    ful = span("erp-fulfillment", "POST /shipments", parent=cli.span_id, http=201)
    lg = log("fulfillment", 9, "WARNING", "notification sent without recipient", ful, order_id=1)
    bad = AssertionResult(assertion_id="notif", type="db", passed=False)
    res = result(step_status=Verdict.PASSED, assertions=[bad], status=Verdict.FAILED)
    v, ctx = RCAAgent().analyse(res, TraceIndex("r1", [root, crm, cli, ful], [lg]), JOURNEY, diffs=[])
    assert (v.suspected_service, v.fault_category) == ("crm", "logic_bug")
    assert v.ranked_services == ["crm", "fulfillment"]
    assert invalid_evidence(v, ctx) == []


def test_conclusive_failed_checks_vote_for_data_owner_including_invariants():
    fails = [AssertionResult(assertion_id=i, type=t, passed=False) for i, t in
             [("inv", "db"), ("tax", "invariant"), ("notif", "db")]]
    v, _ = RCAAgent().analyse(result(step_status=Verdict.PASSED, assertions=fails, status=Verdict.FAILED),
                              TraceIndex("r1", []), JOURNEY, diffs=[])
    assert (v.suspected_service, v.fault_category) == ("billing", "logic_bug")


def test_inconclusive_api_check_is_contract_drift_of_that_service():
    a = AssertionResult(assertion_id="tax_api", type="api", passed=False, inconclusive=True,
                        message="inconclusive: 0.tax_amt not present in response")
    v, _ = RCAAgent().analyse(result(assertions=[a]), TraceIndex("r1", []), JOURNEY, diffs=[])
    assert (v.suspected_service, v.fault_category) == ("billing", "ui_drift")


def test_unresolved_grounding_is_ui_drift_with_grounding_evidence():
    g = GroundingRecord(purpose="action", intent="Customer dropdown", selector="#customer-select", tier=None,
                        method="unresolved")
    root = span("erp-qa-runner", "qa.step s1", kind="INTERNAL", status="ERROR", exc="GroundingError")
    v, ctx = RCAAgent().analyse(result(error="GroundingError: could not ground", grounding=[g]),
                                TraceIndex("r1", [root]), JOURNEY, diffs=[])
    assert (v.suspected_service, v.fault_category) == ("ui", "ui_drift")
    assert {e.kind for e in v.evidence} == {"ui_diff", "span"}
    assert invalid_evidence(v, ctx) == []


def test_failed_checks_after_a_rejection_are_consequences():
    idx, res = _tax_region_run()
    res.steps[0].status = Verdict.FAILED
    res.final_assertions.extend(AssertionResult(assertion_id=i, type=t, passed=False, inconclusive=inc)
                                for i, t, inc in [("inv", "db", False), ("tax", "invariant", False),
                                                  ("tax_api", "api", True)])
    d = RowDiff("crm", "customers", "C002", "changed", "tax_region", "IN-MH", "IN-XX")
    v, _ = RCAAgent().analyse(res, idx, JOURNEY, diffs=[d])
    assert (v.suspected_service, v.fault_category) == ("crm", "data_fault")


def test_expected_rejection_in_a_passed_step_is_ignored():
    spans, _ = confirm_chain("billing", origin_http=422)
    fails = [AssertionResult(assertion_id="notif", type="db", passed=False)]
    v, _ = RCAAgent().analyse(result(step_status=Verdict.PASSED, assertions=fails, status=Verdict.FAILED),
                              TraceIndex("r1", spans), JOURNEY, diffs=[])
    assert (v.suspected_service, v.fault_category) == ("fulfillment", "logic_bug")


def test_no_evidence_gives_unknown_without_pointers():
    v, _ = RCAAgent().analyse(result(), TraceIndex("r1", []), JOURNEY, diffs=[])
    assert (v.suspected_service, v.fault_category, v.evidence) == ("unknown", "unknown", [])


# ------------------------------------------------------------------ evidence validation
def test_validator_flags_fabricated_span_log_quote_and_diff():
    idx, res = _tax_region_run()
    real = idx.logs[0]
    v = RCAVerdict(run_id="r1", journey_id="j1", suspected_service="billing", ranked_services=["billing"],
                   fault_category="data_fault", confidence=0.5, summary="x", produced_by="t", evidence=[
                       EvidencePointer(kind="span", ref="f" * 16, quote="made up"),
                       EvidencePointer(kind="log", ref=real.ref, quote="something it never said"),
                       EvidencePointer(kind="log", ref="log:billing:999", quote="x"),
                       EvidencePointer(kind="db_diff", ref="db_diff:billing.tax_rates[DE]:deleted", quote="x"),
                       EvidencePointer(kind="log", ref=real.ref, quote=real.message)])
    bad = invalid_evidence(v, RCAContext(index=idx, result=res, diffs=[]))
    assert len(bad) == 4
    assert any("quote not in line" in b for b in bad) and any("no such span" in b for b in bad)


# ------------------------------------------------------------------ baselines / LLM
def test_naive_baselines_blame_the_surface():
    spans, _ = confirm_chain("fulfillment", origin_exc="RuntimeError")
    idx = TraceIndex("r1", spans, [log("crm", 1, "ERROR", "order confirmation failed", spans[1])])
    res = result()
    assert BASELINES["first_error_span"](res, idx, JOURNEY).suspected_service == "crm"
    assert BASELINES["most_error_logs"](res, idx, JOURNEY).suspected_service == "crm"
    assert BASELINES["assertion_owner"](res, idx, JOURNEY).suspected_service == "unknown"


def test_llm_baseline_reports_unavailable_without_credentials(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_FEDERATION_RULE_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    ok, why = RawLogLLMBaseline().available()
    assert not ok and ("credentials" in why or "not installed" in why)


# ------------------------------------------------------------------ reference-data probe
def _db(path, rows):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE tax_rates (region TEXT PRIMARY KEY, rate_bps INTEGER)")
    c.execute("CREATE TABLE invoices (id INTEGER PRIMARY KEY, region TEXT)")
    c.executemany("INSERT INTO tax_rates VALUES (?, ?)", rows)
    c.commit()
    c.close()


def test_probe_reports_deleted_changed_and_ignores_transactional_tables(tmp_path):
    base, cur = tmp_path / "b.sqlite3", tmp_path / "c.sqlite3"
    _db(base, [("DE", 1900), ("IN-MH", 1800)])
    _db(cur, [("IN-MH", 1700), ("FR", 2000)])
    c = sqlite3.connect(cur)
    c.execute("INSERT INTO invoices VALUES (1, 'DE')")
    c.commit()
    c.close()
    sb = Sandbox(schema_version=1, ui_url="http://x", collector_url="http://x", services={
        "billing": ServiceInfo(url="http://x", db_path=str(cur), baseline_snapshot=str(base))})
    got = {(d.table, d.key, d.kind, d.column) for d in ReferenceDataProbe(sb).diffs()}
    assert got == {("tax_rates", "DE", "deleted", None), ("tax_rates", "FR", "inserted", None),
                   ("tax_rates", "IN-MH", "changed", "rate_bps")}


@pytest.mark.parametrize("kind,key,after,value,hit", [
    ("deleted", "DE", None, "DE", True), ("deleted", "DE", None, "FR", False),
    ("changed", "C002", "IN-XX", "IN-XX", True), ("changed", "C002", "IN-XX", "C002", False)])
def test_rowdiff_mentions(kind, key, after, value, hit):
    assert RowDiff("s", "t", key, kind, "c" if kind == "changed" else None, None, after).mentions(value) is hit


# ------------------------------------------------------------------ FAIL-004
def test_failed_check_over_deleted_reference_row_is_a_data_fault():
    j = Journey.model_validate({**JOURNEY.model_dump(), "final_assertions": [
        {"type": "invariant", "id": "ledger", "name": "stock_ledger_consistent"}]})
    fails = [AssertionResult(assertion_id="ledger", type="invariant", passed=False)]
    d = RowDiff("inventory", "products", "SKU-1002", "deleted")
    stock = RowDiff("inventory", "products", "SKU-1001", "changed", "stock_on_hand", 50, 48)
    res = result(step_status=Verdict.PASSED, assertions=fails, status=Verdict.FAILED)
    v, ctx = RCAAgent().analyse(res, TraceIndex("r1", []), j, diffs=[d, stock])
    assert (v.suspected_service, v.fault_category) == ("inventory", "data_fault")
    assert invalid_evidence(v, ctx) == []
    v2, _ = RCAAgent().analyse(res, TraceIndex("r1", []), j, diffs=[stock])   # cell changes alone: still logic
    assert v2.fault_category == "logic_bug"


def test_step_input_naming_deleted_master_row_is_a_data_fault():
    j = Journey.model_validate({
        "journey_id": "j1", "title": "t", "services": ["ui"], "steps": [{
            "step_id": "s1", "description": "d", "action": {
                "type": "ui", "kind": "select", "value": "SKU-1002",
                "target": {"selector": "#sku-select", "intent": "Product dropdown"}}}]})
    root = span("erp-qa-runner", "qa.step s1", kind="INTERNAL", status="ERROR", exc="TimeoutError")
    res = result(error="TimeoutError: Locator.select_option: Timeout 5000ms exceeded.")
    v, ctx = RCAAgent().analyse(res, TraceIndex("r1", [root]), j,
                                diffs=[RowDiff("inventory", "products", "SKU-1002", "deleted")])
    assert (v.suspected_service, v.fault_category) == ("inventory", "data_fault")
    assert invalid_evidence(v, ctx) == []


# ------------------------------------------------------------------ local LLM backend (Ollama)
def test_ollama_baseline_parses_answer_and_its_pointers_are_validated(monkeypatch):
    import httpx

    from erp_qa.rca.llm import OllamaRawLogBaseline
    idx, res = _tax_region_run()
    real = idx.logs[0]
    answer = json.dumps({"suspected_service": "billing", "fault_category": "data_fault", "summary": "s",
                         "evidence": [{"kind": "log", "ref": real.ref, "quote": real.message},
                                      {"kind": "span", "ref": "f" * 16, "quote": "invented"}]})

    class R:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"content": answer}, "prompt_eval_count": 10, "eval_count": 5, "done_reason": "stop"}
    sent = {}
    monkeypatch.setattr(httpx, "post", lambda url, json, timeout: sent.update(json) or R())
    v, meta = OllamaRawLogBaseline("m")(res, idx)
    assert meta["status"] == "ok" and sent["options"]["temperature"] == 0 and "format" in sent
    assert real.ref in sent["messages"][0]["content"]
    assert (v.suspected_service, v.fault_category) == ("billing", "data_fault")
    bad = invalid_evidence(v, RCAContext(index=idx, result=res, diffs=[]))
    assert bad == [f"span:{'f' * 16} (no such span in run)"]


def test_ollama_baseline_unparseable_answer_is_unknown(monkeypatch):
    import httpx

    from erp_qa.rca.llm import OllamaRawLogBaseline
    idx, res = _tax_region_run()

    class R:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"content": "not json"}}
    monkeypatch.setattr(httpx, "post", lambda *a, **k: R())
    v, meta = OllamaRawLogBaseline("m")(res, idx)
    assert meta["status"] == "unparseable" and v.suspected_service == "unknown"
