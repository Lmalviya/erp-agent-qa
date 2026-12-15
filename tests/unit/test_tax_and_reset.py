from mock_erp.common.db import ServiceDB
from mock_erp.services.billing import compute_tax_cents  # noqa: E402  (imports app; no server started)
from erp_qa.verification.assertions import oracle_tax_cents


def test_service_tax_agrees_with_independent_oracle():
    # Exhaustive over a range incl. every .5 rounding boundary for the seeded rates.
    for rate in (0, 725, 1800, 1900):
        for subtotal in range(0, 20_001):
            assert compute_tax_cents(subtotal, rate) == oracle_tax_cents(subtotal, rate), (subtotal, rate)


def test_known_values():
    assert oracle_tax_cents(3750, 1800) == 675       # golden happy path
    assert oracle_tax_cents(1000, 725) == 73         # 72.5 rounds half-up
    assert oracle_tax_cents(1, 1800) == 0


def test_restore_baseline_resets_rows_and_autoincrement(tmp_path):
    db = ServiceDB("crm", tmp_path / "crm.sqlite3", tmp_path / "crm.baseline.sqlite3")
    db.build_baseline()
    db.restore_baseline()
    for _ in range(2):
        with db.tx() as c:
            first = c.execute("INSERT INTO orders (customer_id, status) VALUES ('C001', 'DRAFT')").lastrowid
        assert first == 1
        assert len(db.query("SELECT * FROM orders")) == 1
        db.restore_baseline()
        assert db.query("SELECT * FROM orders") == []
    assert len(db.query("SELECT * FROM customers")) == 5
