"""All SQL of the service. Business tables are read only; writes go to the forecast tables."""

from datetime import date
from uuid import UUID, uuid4

import pandas as pd
from sqlalchemy import Connection, text

# The backend Flyway schema (V1.9) stores run status and monthly_revenues.value_type as integers.
# Timestamps are Ho Chi Minh wall-clock TIMESTAMP, like the backend mappers.
NOW_HCM = "now() AT TIME ZONE 'Asia/Ho_Chi_Minh'"
RUN_STATUS = {"RUNNING": 0, "SUCCESS": 1, "FAILED": 2}
VALUE_TYPE = {"ACTUAL": 0, "FORECAST": 1}
_STATUS_NAME = {value: name for name, value in RUN_STATUS.items()}
_VALUE_TYPE_NAME = {value: name for name, value in VALUE_TYPE.items()}

RUN_COLUMNS = """forecast_run_id, status, as_of, horizon_months, trend_count,
                 error_message, started_at, finished_at"""
TREND_COLUMNS = "shop_id, drink_id, drink_key, drink_name, trend, change_pct, model, backtest_wape"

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


def insert_run(conn: Connection, forecast_run_id: UUID, as_of: date, horizon_months: int) -> None:
    # Only called while holding the advisory lock, so any RUNNING row left is from a dead process
    conn.execute(
        text(f"""UPDATE forecast_runs SET status = :failed, finished_at = {NOW_HCM},
                error_message = 'Interrupted' WHERE status = :running"""),
        {"failed": RUN_STATUS["FAILED"], "running": RUN_STATUS["RUNNING"]},
    )
    conn.execute(
        text(f"""INSERT INTO forecast_runs
                (forecast_run_id, status, as_of, horizon_months, started_at)
                VALUES (:forecast_run_id, :status, :as_of, :horizon, {NOW_HCM})"""),
        {
            "forecast_run_id": str(forecast_run_id),
            "status": RUN_STATUS["RUNNING"],
            "as_of": as_of,
            "horizon": horizon_months,
        },
    )


def save_results(
    conn: Connection, forecast_run_id: UUID, trends: list[dict], monthly_revenues: list[dict]
) -> None:
    run = {"forecast_run_id": str(forecast_run_id)}
    if trends:
        conn.execute(
            text("""INSERT INTO item_trends (item_trend_id, forecast_run_id, shop_id, drink_id,
                    drink_key, drink_name, trend, change_pct, model, backtest_wape)
                    VALUES (:item_trend_id, :forecast_run_id, :shop_id, :drink_id, :drink_key,
                    :drink_name, :trend, :change_pct, :model, :backtest_wape)"""),
            [row | run | {"item_trend_id": str(uuid4())} for row in trends],
        )
    if monthly_revenues:
        conn.execute(
            text("""INSERT INTO monthly_revenues (monthly_revenue_id, forecast_run_id, shop_id,
                    drink_key, month_start, value_type, revenue, is_partial)
                    VALUES (:monthly_revenue_id, :forecast_run_id, :shop_id, :drink_key,
                    :month_start, :value_type, :revenue, :is_partial)"""),
            [
                row
                | run
                | {"monthly_revenue_id": str(uuid4()), "value_type": VALUE_TYPE[row["value_type"]]}
                for row in monthly_revenues
            ],
        )


def finish_run(
    conn: Connection,
    forecast_run_id: UUID,
    status: str,
    trend_count: int = 0,
    error: str | None = None,
) -> None:
    conn.execute(
        text(f"""UPDATE forecast_runs SET status = :status, trend_count = :count,
                error_message = :error, finished_at = {NOW_HCM}
                WHERE forecast_run_id = :forecast_run_id"""),
        {
            "forecast_run_id": str(forecast_run_id),
            "status": RUN_STATUS[status],
            "count": trend_count,
            "error": error,
        },
    )


def delete_old_runs(conn: Connection, keep: int) -> None:
    conn.execute(
        text("""DELETE FROM forecast_runs WHERE forecast_run_id NOT IN (
                SELECT forecast_run_id FROM forecast_runs ORDER BY started_at DESC LIMIT :keep)"""),
        {"keep": keep},
    )


def _run(row) -> dict | None:
    if row is None:
        return None
    run = dict(row)
    run["status"] = _STATUS_NAME[run["status"]]
    return run


def get_run(conn: Connection, forecast_run_id: UUID) -> dict | None:
    row = (
        conn.execute(
            text(
                f"SELECT {RUN_COLUMNS} FROM forecast_runs WHERE forecast_run_id = :forecast_run_id"
            ),
            {"forecast_run_id": str(forecast_run_id)},
        )
        .mappings()
        .first()
    )
    return _run(row)


def get_latest_success(conn: Connection) -> dict | None:
    row = (
        conn.execute(
            text(f"""SELECT {RUN_COLUMNS} FROM forecast_runs WHERE status = :success
                ORDER BY started_at DESC LIMIT 1"""),
            {"success": RUN_STATUS["SUCCESS"]},
        )
        .mappings()
        .first()
    )
    return _run(row)


def _scope(shop_id: UUID | None) -> str:
    return "shop_id IS NULL" if shop_id is None else "shop_id = :shop_id"


def get_trends(
    conn: Connection,
    forecast_run_id: UUID,
    shop_id: UUID | None,
    drink_key: str | None,
    trend: str | None,
) -> list[dict]:
    filters = ["forecast_run_id = :forecast_run_id", _scope(shop_id)]
    if drink_key:
        filters.append("drink_key = :drink_key")
    if trend:
        filters.append("trend = :trend")
    # Only fixed fragments are joined into the SQL; every value is a bind parameter
    sql = f"""SELECT {TREND_COLUMNS} FROM item_trends WHERE {" AND ".join(filters)}
              ORDER BY drink_name"""
    params = {
        "forecast_run_id": str(forecast_run_id),
        "shop_id": str(shop_id),
        "drink_key": drink_key,
        "trend": trend,
    }
    return [dict(row) for row in conn.execute(text(sql), params).mappings()]


def get_monthly_revenues(
    conn: Connection, forecast_run_id: UUID, shop_id: UUID | None, drink_keys: list[str]
) -> list[dict]:
    sql = f"""SELECT drink_key, month_start, value_type, revenue, is_partial FROM monthly_revenues
              WHERE forecast_run_id = :forecast_run_id AND {_scope(shop_id)}
              AND drink_key = ANY(:drink_keys)
              ORDER BY drink_key, month_start, value_type"""
    params = {
        "forecast_run_id": str(forecast_run_id),
        "shop_id": str(shop_id),
        "drink_keys": drink_keys,
    }
    return [
        dict(row) | {"value_type": _VALUE_TYPE_NAME[row["value_type"]]}
        for row in conn.execute(text(sql), params).mappings()
    ]
