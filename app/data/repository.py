"""All SQL of the service. Business tables are read only; writes go to the `ai` schema."""

from datetime import date
from uuid import UUID

import pandas as pd
from sqlalchemy import Connection, text

# Same revenue rules as the backend GetRevenueMapper: paid (status 1) and not soft deleted.
SALES_SQL = text("""
    SELECT i.shop_id, d.drink_name, CAST(i.created_at AS date) AS sale_date,
           SUM(x.quantity * x.unit_price) AS revenue
    FROM invoices i
    JOIN shops s ON s.shop_id = i.shop_id
    JOIN invoice_details x ON x.invoice_id = i.invoice_id AND x.deleted_at IS NULL
    JOIN drink_details dd ON dd.drink_detail_id = x.drink_detail_id
    JOIN drinks d ON d.drink_id = dd.drink_id
    WHERE i.status = 1
      AND i.deleted_at IS NULL AND i.is_deleted = FALSE
      AND s.deleted_at IS NULL AND s.is_deleted = FALSE
      AND i.created_at < :as_of
    GROUP BY i.shop_id, d.drink_name, CAST(i.created_at AS date)
""")

ACTIVE_DRINKS_SQL = text("""
    SELECT d.shop_id, d.drink_id, d.drink_name
    FROM drinks d
    JOIN shops s ON s.shop_id = d.shop_id
    WHERE d.deleted_at IS NULL AND d.is_deleted = FALSE AND d.status = 1
      AND s.deleted_at IS NULL AND s.is_deleted = FALSE
    ORDER BY d.shop_id, d.drink_id
""")


def load_sales(conn: Connection, as_of: date) -> pd.DataFrame:
    result = conn.execute(SALES_SQL, {"as_of": as_of})
    return pd.DataFrame(result.fetchall(), columns=list(result.keys()))


def load_active_drinks(conn: Connection) -> pd.DataFrame:
    result = conn.execute(ACTIVE_DRINKS_SQL)
    return pd.DataFrame(result.fetchall(), columns=list(result.keys()))


def insert_run(conn: Connection, run_id: UUID, as_of: date, horizon_months: int) -> None:
    # Only called while holding the advisory lock, so any RUNNING row left is from a dead process
    conn.execute(
        text("""UPDATE ai.forecast_runs SET status = 'FAILED', finished_at = now(),
                error_message = 'Interrupted' WHERE status = 'RUNNING'""")
    )
    conn.execute(
        text("""INSERT INTO ai.forecast_runs (run_id, status, as_of, horizon_months)
                VALUES (:run_id, 'RUNNING', :as_of, :horizon)"""),
        {"run_id": str(run_id), "as_of": as_of, "horizon": horizon_months},
    )


def save_results(conn: Connection, run_id: UUID, trends: list[dict], points: list[dict]) -> None:
    run = {"run_id": str(run_id)}
    if trends:
        conn.execute(
            text("""INSERT INTO ai.item_trends (run_id, shop_id, drink_id, item_key, drink_name,
                    trend, change_pct, model, backtest_wape)
                    VALUES (:run_id, :shop_id, :drink_id, :item_key, :drink_name,
                    :trend, :change_pct, :model, :backtest_wape)"""),
            [row | run for row in trends],
        )
    if points:
        conn.execute(
            text("""INSERT INTO ai.monthly_points
                    (run_id, shop_id, item_key, month, kind, revenue, is_partial)
                    VALUES (:run_id, :shop_id, :item_key, :month, :kind, :revenue, :is_partial)"""),
            [row | run for row in points],
        )


def finish_run(
    conn: Connection, run_id: UUID, status: str, series_count: int = 0, error: str | None = None
) -> None:
    conn.execute(
        text("""UPDATE ai.forecast_runs SET status = :status, series_count = :count,
                error_message = :error, finished_at = now() WHERE run_id = :run_id"""),
        {"run_id": str(run_id), "status": status, "count": series_count, "error": error},
    )


def delete_old_runs(conn: Connection, keep: int) -> None:
    conn.execute(
        text("""DELETE FROM ai.forecast_runs WHERE run_id NOT IN (
                SELECT run_id FROM ai.forecast_runs ORDER BY started_at DESC LIMIT :keep)"""),
        {"keep": keep},
    )


def get_run(conn: Connection, run_id: UUID) -> dict | None:
    row = (
        conn.execute(
            text("SELECT * FROM ai.forecast_runs WHERE run_id = :run_id"), {"run_id": str(run_id)}
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def get_latest_success(conn: Connection) -> dict | None:
    row = (
        conn.execute(
            text("""SELECT * FROM ai.forecast_runs WHERE status = 'SUCCESS'
                ORDER BY started_at DESC LIMIT 1""")
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def _scope(shop_id: UUID | None) -> str:
    return "shop_id IS NULL" if shop_id is None else "shop_id = :shop_id"


def get_trends(
    conn: Connection, run_id: UUID, shop_id: UUID | None, item_key: str | None, trend: str | None
) -> list[dict]:
    filters = ["run_id = :run_id", _scope(shop_id)]
    if item_key:
        filters.append("item_key = :item_key")
    if trend:
        filters.append("trend = :trend")
    # Only fixed fragments are joined into the SQL; every value is a bind parameter
    sql = f"SELECT * FROM ai.item_trends WHERE {' AND '.join(filters)} ORDER BY drink_name"
    params = {"run_id": str(run_id), "shop_id": str(shop_id), "item_key": item_key, "trend": trend}
    return [dict(row) for row in conn.execute(text(sql), params).mappings()]


def get_points(
    conn: Connection, run_id: UUID, shop_id: UUID | None, item_keys: list[str]
) -> list[dict]:
    sql = f"""SELECT item_key, month, kind, revenue, is_partial FROM ai.monthly_points
              WHERE run_id = :run_id AND {_scope(shop_id)} AND item_key = ANY(:item_keys)
              ORDER BY item_key, month, kind"""
    params = {"run_id": str(run_id), "shop_id": str(shop_id), "item_keys": item_keys}
    return [dict(row) for row in conn.execute(text(sql), params).mappings()]
