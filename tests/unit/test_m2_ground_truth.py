from pathlib import Path

import pytest

from benchmarks.harness import exposed, journey_facts
from erp_qa.journeys.loader import load_journeys
from mock_erp.mutations.registry import CATALOG, get_mutation

REPO = Path(__file__).resolve().parents[2]
JOURNEYS = load_journeys(REPO / "journeys" / "golden")


def test_suite_has_30_plus_journeys():
    assert len(JOURNEYS) >= 30


def test_catalog_covers_all_three_injector_groups():
    assert {m.group for m in CATALOG} == {"ui_schema_drift", "backend_logic", "data_state"}
    assert {m.rca_label for m in CATALOG} == {"ui_drift", "logic_bug", "data_fault", "infra_error"}


def test_data_mutations_are_reversible_pairs():
    for m in CATALOG:
        assert bool(m.apply_sql) == bool(m.revert_sql), m.id


@pytest.mark.parametrize("m", CATALOG, ids=lambda m: m.id)
def test_every_mutation_is_exposed_by_at_least_one_golden_journey(m):
    facts = [journey_facts(j) for j in JOURNEYS]
    assert any(exposed(m, f) for f in facts), f"{m.id} is not exercised by the golden suite"


def test_truncation_bug_is_exposed_only_by_half_rounding_cases():
    m = get_mutation("logic.billing_tax_truncation")
    ids = {j.journey_id for j in JOURNEYS if exposed(m, journey_facts(j))}
    assert "o2c-happy-001" not in ids          # 37.50 * 18% = 6.75 exactly
    assert "o2c-ui-004" in ids                 # 12.50 * 19% = 2.375


def test_generated_journeys_are_up_to_date():
    import subprocess, sys
    r = subprocess.run([sys.executable, str(REPO / "journeys" / "generate_golden.py"), "--check"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
