"""M2 exit criterion: fault injectors toggle via API and reset without polluting later runs."""
import sqlite3
from pathlib import Path

import httpx
import pytest

from benchmarks.harness import SandboxControl
from erp_qa.core.schemas import Verdict
from erp_qa.execution.journey_executor import JourneyExecutor
from erp_qa.journeys.loader import load_journey
from mock_erp.mutations.registry import CATALOG, get_mutation

pytestmark = pytest.mark.e2e
HAPPY = Path(__file__).resolve().parents[2] / "journeys" / "golden" / "o2c_happy_001.yaml"


def dump(db_path: str) -> dict:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in tables}
    finally:
        conn.close()


def test_unknown_or_misrouted_mutation_rejected(sandbox):
    assert httpx.post(f"{sandbox.url('crm')}/admin/mutations/nope").status_code == 400
    assert httpx.post(f"{sandbox.url('crm')}/admin/mutations/logic.billing_wrong_gst_rate").status_code == 400


def test_toggle_on_off_each_mutation(sandbox):
    ctl = SandboxControl(sandbox)
    ctl.reset()
    for m in CATALOG:
        ctl.apply(m.id)
        assert m.id in ctl.active()[m.root_service]
        r = httpx.delete(f"{sandbox.url(m.root_service)}/admin/mutations/{m.id}")
        assert r.status_code == 200 and m.id not in r.json()["active"]


def test_data_mutation_revert_restores_exact_rows(sandbox):
    ctl = SandboxControl(sandbox)
    ctl.reset()
    for mid in ("data.crm_invalid_tax_region", "data.inventory_missing_sku", "data.billing_missing_tax_rate"):
        m = get_mutation(mid)
        db = sandbox.services[m.root_service].db_path
        before = dump(db)
        ctl.apply(mid)
        assert dump(db) != before
        httpx.delete(f"{sandbox.url(m.root_service)}/admin/mutations/{mid}").raise_for_status()
        assert dump(db) == before, mid


def test_apply_everything_then_reset_leaves_no_residue(sandbox):
    ctl = SandboxControl(sandbox)
    ctl.reset()
    baseline = {s: dump(i.db_path) for s, i in sandbox.services.items() if i.db_path}
    ex = JourneyExecutor(sandbox)
    for m in CATALOG:
        ctl.apply(m.id)
    dirty = ex.run(load_journey(HAPPY), reset=False)          # run with every fault on
    assert dirty.status != Verdict.PASSED
    ctl.reset()
    assert all(v == [] for v in ctl.active().values())
    assert {s: dump(i.db_path) for s, i in sandbox.services.items() if i.db_path} == baseline
    assert ex.run(load_journey(HAPPY), reset=False).status == Verdict.PASSED
