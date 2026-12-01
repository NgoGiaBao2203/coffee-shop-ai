from datetime import date
from unittest.mock import MagicMock
from uuid import UUID

import pytest

from app.data import repository

RUN_ID = UUID("00000000-0000-0000-0000-000000000001")
SHOP_ID = UUID("00000000-0000-0000-0000-000000000002")
AS_OF = date(2026, 12, 1)


def sql(conn, index=-1) -> str:
    return " ".join(str(conn.execute.call_args_list[index].args[0]).split())


def params(conn, index=-1):
    return conn.execute.call_args_list[index].args[1]


def result_with_rows(columns, rows):
    result = MagicMock()
    result.fetchall.return_value = rows
    result.keys.return_value = columns
    return result


def result_with_mappings(rows):
    result = MagicMock()
    result.mappings.return_value.first.return_value = rows[0] if rows else None
    result.mappings.return_value.__iter__.return_value = iter(rows)
    return result


# =========================================================================
# READ BUSINESS TABLES
# =========================================================================
def test_load_sales_applies_backend_revenue_rules():
    conn = MagicMock()
    conn.execute.return_value = result_with_rows(
        ["shop_id", "drink_name", "sale_date", "revenue"], [(SHOP_ID, "Latte", AS_OF, 1000)]
    )

    frame = repository.load_sales(conn, AS_OF)

    assert frame.to_dict("records") == [
        {"shop_id": SHOP_ID, "drink_name": "Latte", "sale_date": AS_OF, "revenue": 1000}
    ]
    query = sql(conn)
    for rule in (
        "i.status = 1",
        "i.deleted_at IS NULL AND i.is_deleted = FALSE",
        "s.deleted_at IS NULL AND s.is_deleted = FALSE",
        "x.deleted_at IS NULL",
        "i.created_at < :as_of",
    ):
        assert rule in query
    assert params(conn) == {"as_of": AS_OF}


def test_load_active_drinks_only_on_sale():
    conn = MagicMock()
    conn.execute.return_value = result_with_rows(["shop_id", "drink_id", "drink_name"], [])

    assert repository.load_active_drinks(conn).empty
    assert "d.status = 1" in sql(conn)


# =========================================================================
# WRITE RUNS
# =========================================================================
def test_insert_run_fails_interrupted_runs_first():
    conn = MagicMock()
    repository.insert_run(conn, RUN_ID, AS_OF, 3)
    assert "error_message = 'Interrupted' WHERE status = 'RUNNING'" in sql(conn, 0)
    assert params(conn) == {"run_id": str(RUN_ID), "as_of": AS_OF, "horizon": 3}


def test_save_results_adds_run_id_to_every_row():
    conn = MagicMock()
    repository.save_results(conn, RUN_ID, [{"item_key": "a"}], [{"item_key": "a", "month": AS_OF}])
    assert "ai.item_trends" in sql(conn, 0)
    assert params(conn, 0) == [{"item_key": "a", "run_id": str(RUN_ID)}]
    assert "ai.monthly_points" in sql(conn, 1)
    assert params(conn, 1) == [{"item_key": "a", "month": AS_OF, "run_id": str(RUN_ID)}]


def test_save_results_with_nothing_to_store():
    conn = MagicMock()
    repository.save_results(conn, RUN_ID, [], [])
    conn.execute.assert_not_called()


def test_finish_run():
    conn = MagicMock()
    repository.finish_run(conn, RUN_ID, "FAILED", error="boom")
    assert params(conn) == {"run_id": str(RUN_ID), "status": "FAILED", "count": 0, "error": "boom"}


def test_delete_old_runs_keeps_latest():
    conn = MagicMock()
    repository.delete_old_runs(conn, 12)
    assert "ORDER BY started_at DESC LIMIT :keep" in sql(conn)
    assert params(conn) == {"keep": 12}


# =========================================================================
# READ RESULTS
# =========================================================================
@pytest.mark.parametrize("found", [True, False])
def test_get_run(found):
    conn = MagicMock()
    conn.execute.return_value = result_with_mappings([{"run_id": RUN_ID}] if found else [])
    assert repository.get_run(conn, RUN_ID) == ({"run_id": RUN_ID} if found else None)
    assert params(conn) == {"run_id": str(RUN_ID)}


@pytest.mark.parametrize("found", [True, False])
def test_get_latest_success(found):
    conn = MagicMock()
    conn.execute.return_value = result_with_mappings([{"run_id": RUN_ID}] if found else [])
    assert repository.get_latest_success(conn) == ({"run_id": RUN_ID} if found else None)
    assert "status = 'SUCCESS'" in sql(conn)


def test_get_trends_for_chain_without_filters():
    conn = MagicMock()
    conn.execute.return_value = result_with_mappings([{"item_key": "a"}])

    assert repository.get_trends(conn, RUN_ID, None, None, None) == [{"item_key": "a"}]
    assert "WHERE run_id = :run_id AND shop_id IS NULL ORDER BY" in sql(conn)


def test_get_trends_for_shop_with_filters_uses_bind_parameters():
    conn = MagicMock()
    conn.execute.return_value = result_with_mappings([])

    repository.get_trends(conn, RUN_ID, SHOP_ID, "x' OR 1=1 --", "UP")

    query = sql(conn)
    assert "shop_id = :shop_id AND item_key = :item_key AND trend = :trend" in query
    assert "OR 1=1" not in query
    assert params(conn)["item_key"] == "x' OR 1=1 --"


@pytest.mark.parametrize(
    ("shop_id", "scope"), [(None, "shop_id IS NULL"), (SHOP_ID, "shop_id = :shop_id")]
)
def test_get_points(shop_id, scope):
    conn = MagicMock()
    conn.execute.return_value = result_with_mappings([{"item_key": "a"}])

    assert repository.get_points(conn, RUN_ID, shop_id, ["a"]) == [{"item_key": "a"}]
    assert scope in sql(conn)
    assert params(conn)["item_keys"] == ["a"]
