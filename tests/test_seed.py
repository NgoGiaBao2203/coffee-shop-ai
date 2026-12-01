from unittest.mock import MagicMock

import pandas as pd
import pytest

from app.seed import synthetic

SHOP = "00000000-0000-0000-0000-000000000001"
DRINKS = pd.DataFrame([{"shop_id": SHOP, "drink_id": "d", "drink_name": "Latte"}])
VARIANT = {"shop_id": SHOP, "drink_name": "Latte", "drink_detail_id": "v", "price": 30000}


def conn_returning(*results):
    """Fake connection whose execute() calls return `results` in order."""
    conn = MagicMock()
    conn.execute.side_effect = list(results)
    return conn


def rows(*mappings):
    result = MagicMock()
    result.mappings.return_value = list(mappings)
    return result


def scalar(value):
    result = MagicMock()
    result.scalar.return_value = value
    return result


def test_load_catalog_requires_active_drinks(monkeypatch):
    monkeypatch.setattr(synthetic.repository, "load_active_drinks", lambda conn: DRINKS.iloc[0:0])
    with pytest.raises(synthetic.SeedError, match="No active drinks"):
        synthetic.load_catalog(MagicMock())


def test_load_catalog_requires_a_priced_size(monkeypatch):
    monkeypatch.setattr(synthetic.repository, "load_active_drinks", lambda conn: DRINKS)
    with pytest.raises(synthetic.SeedError, match="no priced size"):
        synthetic.load_catalog(conn_returning(rows()))


def test_load_catalog_requires_a_profile(monkeypatch):
    monkeypatch.setattr(synthetic.repository, "load_active_drinks", lambda conn: DRINKS)
    conn = conn_returning(rows(VARIANT), [], scalar(None))
    with pytest.raises(synthetic.SeedError, match="No profile"):
        synthetic.load_catalog(conn)


def test_load_catalog_falls_back_to_any_profile_for_unassigned_shop(monkeypatch):
    monkeypatch.setattr(synthetic.repository, "load_active_drinks", lambda conn: DRINKS)
    variants, staff = synthetic.load_catalog(conn_returning(rows(VARIANT), [], scalar("p-1")))
    assert variants == [VARIANT]
    assert staff == {SHOP: "p-1"}


def test_purge_without_synthetic_data_deletes_nothing():
    conn = conn_returning(scalar(0))
    assert synthetic.purge(conn) == 0
    assert conn.execute.call_count == 1


PLAN = synthetic.SeedPlan(
    invoices=[{"invoice_id": "i-1"}, {"invoice_id": "i-2"}],
    details=[{"invoice_detail_id": "d-1"}],
    scenarios={},
)


def test_insert_plan_writes_invoices_details_and_registry():
    conn = conn_returning(scalar(0), None, None, None)
    synthetic.insert_plan(conn, PLAN)
    calls = conn.execute.call_args_list
    assert "INSERT INTO invoices" in str(calls[1].args[0])
    assert calls[1].args[1] == PLAN.invoices
    assert "INSERT INTO invoice_details" in str(calls[2].args[0])
    assert "ai.seeded_invoices" in str(calls[3].args[0])
    assert calls[3].args[1] == [{"invoice_id": "i-1"}, {"invoice_id": "i-2"}]


def test_insert_plan_refuses_second_seed():
    conn = conn_returning(scalar(5))
    with pytest.raises(synthetic.SeedError, match="already exists"):
        synthetic.insert_plan(conn, PLAN)
    assert conn.execute.call_count == 1


def test_purge_deletes_only_registered_invoices():
    conn = conn_returning(scalar(3), None, None, None, None)
    assert synthetic.purge(conn) == 3
    statements = [" ".join(str(c.args[0]).split()) for c in conn.execute.call_args_list[1:]]
    registered = "(SELECT invoice_id FROM ai.seeded_invoices)"
    assert statements == [
        f"DELETE FROM invoice_details WHERE invoice_id IN {registered}",
        f"DELETE FROM invoices WHERE invoice_id IN {registered}",
        "DELETE FROM ai.seeded_invoices",
        "DELETE FROM ai.forecast_runs",
    ]
