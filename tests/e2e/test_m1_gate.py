"""Milestone 1 exit criteria as executable tests."""
import json
import sqlite3
from pathlib import Path

import httpx
import pytest

from erp_qa.core.schemas import Verdict
from erp_qa.execution.journey_executor import JourneyExecutor
from erp_qa.journeys.loader import load_journey
from erp_qa.telemetry.collector_client import CollectorClient
from erp_qa.telemetry.trace_check import check_run_trace
from erp_qa.verification.assertions import AssertionEngine

pytestmark = pytest.mark.e2e
HAPPY = Path(__file__).resolve().parents[2] / "journeys" / "golden" / "o2c_happy_001.yaml"


def test_all_services_healthy(sandbox):
    for name, svc in sandbox.services.items():
        assert httpx.get(f"{svc.url}/health", timeout=5).json()["status"] == "ok", name
    assert httpx.get(f"{sandbox.collector_url}/health", timeout=5).status_code == 200


def test_happy_path_five_consecutive_deterministic_passes_with_connected_traces(sandbox):
    journey = load_journey(HAPPY)
    ex = JourneyExecutor(sandbox)
    client = CollectorClient(sandbox.collector_url)
    fingerprints = set()
    for _ in range(5):
        res = ex.run(journey, reset=True)
        assert res.status == Verdict.PASSED, res.model_dump_json(indent=2)
        tc = check_run_trace(client, res.run_id)
        assert tc.passed, tc.model_dump_json(indent=2)
        assert tc.trace_ids == [res.trace_id]
        fingerprints.add(json.dumps([res.variables, [(a.assertion_id, a.actual) for a in res.final_assertions]],
                                    sort_keys=True, default=str))
    assert len(fingerprints) == 1


def test_without_reset_state_leaks_and_golden_asserts_catch_it(sandbox):
    """Proves the reset is load-bearing: a 2nd run without reset must NOT pass."""
    journey = load_journey(HAPPY)
    ex = JourneyExecutor(sandbox)
    assert ex.run(journey, reset=True).status == Verdict.PASSED
    second = ex.run(journey, reset=False)
    assert second.status == Verdict.FAILED
    failed = {a.assertion_id for a in second.failed_assertions}
    assert {"deterministic_ids_after_reset", "inventory_stock_decremented"} <= failed


def test_negative_control_corrupted_tax_is_caught(sandbox):
    """Assertions are not vacuous: tamper with billing state, the oracle must fail."""
    journey = load_journey(HAPPY)
    ex = JourneyExecutor(sandbox)
    res = ex.run(journey, reset=True)
    assert res.status == Verdict.PASSED
    conn = sqlite3.connect(sandbox.services["billing"].db_path)
    conn.execute("UPDATE invoices SET tax_amt_cents = tax_amt_cents + 1, total_cents = total_cents + 1")
    conn.commit()
    conn.close()
    engine = AssertionEngine(sandbox)
    by_id = {a.id: a for a in journey.final_assertions}
    results = {aid: engine.evaluate(by_id[aid], res.variables) for aid in
               ("billing_invoice", "billing_api_tax_amt", "inv_tax_oracle", "inv_totals")}
    assert not any(r.passed for r in results.values()), {k: r.model_dump() for k, r in results.items()}
    ex.reset_sandbox()


def test_reset_restores_baseline_quickly(sandbox):
    for name, svc in sandbox.services.items():
        if svc.db_path:
            body = httpx.post(f"{svc.url}/admin/reset", timeout=5).json()
            assert body["reset"] is True and body["elapsed_ms"] < 250, (name, body)
