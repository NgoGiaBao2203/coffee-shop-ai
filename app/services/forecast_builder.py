"""Pure transformation: sales + active drinks -> rows to store. No database access here."""

import unicodedata
from datetime import date, timedelta

import numpy as np
import pandas as pd

from app.forecasting import series as ts
from app.forecasting.arima import forecast_all
from app.forecasting.trend import RECENT_WEEKS, Trend, classify


def drink_key(drink_name: str) -> str:
    """Match the same drink across shops, which each own a separate `drinks` row."""
    return " ".join(unicodedata.normalize("NFC", drink_name or "").lower().split())


def _actual_revenues(daily: pd.Series, shop_id: str | None, key: str, as_of: date) -> list[dict]:
    first_sale = daily.index.min()
    month = first_sale.replace(day=1)
    rows = []
    while month < as_of:
        next_month = ts.first_of_next_month(month)
        in_month = daily[(daily.index >= month) & (daily.index < next_month)]
        rows.append(
            {
                "shop_id": shop_id,
                "drink_key": key,
                "month_start": month,
                "value_type": "ACTUAL",
                "revenue": round(float(in_month.sum()), 2),
                "is_partial": first_sale > month or next_month > as_of,
            }
        )
        month = next_month
    return rows


def _forecast_revenues(
    shop_id: str | None, key: str, months: list[date], values: list[float]
) -> list[dict]:
    return [
        {
            "shop_id": shop_id,
            "drink_key": key,
            "month_start": month,
            "value_type": "FORECAST",
            "revenue": round(value, 2),
            "is_partial": False,
        }
        for month, value in zip(months, values, strict=True)
    ]


def _recent_daily(daily: pd.Series, as_of: date) -> float:
    start = max(as_of - timedelta(weeks=RECENT_WEEKS), daily.index.min())
    days = (as_of - start).days
    return float(daily[daily.index >= start].sum()) / days if days > 0 else 0.0


def _forecast_daily(monthly: list[float], months: list[date]) -> float:
    days = (ts.first_of_next_month(months[-1]) - months[0]).days
    return sum(monthly) / days


def build_forecasts(
    sales: pd.DataFrame,
    drinks: pd.DataFrame,
    as_of: date,
    horizon_months: int,
    threshold_pct: float,
) -> tuple[list[dict], list[dict]]:
    """Return (trend rows, monthly revenue rows) for every shop drink and for the chain."""
    if sales.empty or drinks.empty:
        return [], []
    sales = sales.assign(
        shop_id=sales["shop_id"].astype(str),
        drink_key=sales["drink_name"].map(drink_key),
        revenue=sales["revenue"].astype(float),
    )
    drinks = drinks.assign(
        shop_id=drinks["shop_id"].astype(str),
        drink_id=drinks["drink_id"].astype(str),
        drink_key=drinks["drink_name"].map(drink_key),
    ).drop_duplicates(["shop_id", "drink_key"])
    active = {(r.shop_id, r.drink_key): r for r in drinks.itertuples()}

    history = {
        group: frame.groupby("sale_date")["revenue"].sum()
        for group, frame in sales.groupby(["shop_id", "drink_key"])
    }
    keys = [k for k in sorted(history) if k in active]
    weekly = [ts.weekly_series(history[k], as_of) for k in keys]

    months = ts.forecast_months(as_of, horizon_months)
    results = forecast_all(weekly, ts.weeks_needed(as_of, months))

    trends, monthly_revenues = [], []
    chain: dict[str, dict] = {}
    for (shop_id, key), result in zip(keys, results, strict=True):
        daily = history[(shop_id, key)]
        monthly = ts.weekly_to_monthly(result.values, as_of, months)
        recent = _recent_daily(daily, as_of)
        trend, change = classify(recent, _forecast_daily(monthly, months), threshold_pct)
        enough = result.model != "MEAN"
        if not enough:
            trend, change = Trend.INSUFFICIENT_DATA, None
        drink = active[(shop_id, key)]
        trends.append(
            {
                "shop_id": shop_id,
                "drink_id": drink.drink_id,
                "drink_key": key,
                "drink_name": drink.drink_name,
                "trend": trend.value,
                "change_pct": None if change is None else round(change, 2),
                "model": result.model,
                "backtest_wape": None if result.wape is None else round(result.wape, 4),
            }
        )
        monthly_revenues += _forecast_revenues(shop_id, key, months, monthly)

        total = chain.setdefault(
            key,
            {
                "name": drink.drink_name,
                "recent": 0.0,
                "enough": True,
                "monthly": np.zeros(len(months)),
            },
        )
        total["recent"] += recent
        total["monthly"] += np.array(monthly)
        total["enough"] &= enough

    # Shop history, including drinks that are no longer sold there
    for (shop_id, key), daily in history.items():
        if (shop_id, key) in active:
            monthly_revenues += _actual_revenues(daily, shop_id, key, as_of)

    # Chain = sum of the shop forecasts, so the dashboard totals always add up
    chain_history = sales.groupby(["drink_key", "sale_date"])["revenue"].sum()
    for key, total in chain.items():
        monthly = total["monthly"].tolist()
        trend, change = classify(total["recent"], _forecast_daily(monthly, months), threshold_pct)
        if not total["enough"]:
            trend, change = Trend.INSUFFICIENT_DATA, None
        trends.append(
            {
                "shop_id": None,
                "drink_id": None,
                "drink_key": key,
                "drink_name": total["name"],
                "trend": trend.value,
                "change_pct": None if change is None else round(change, 2),
                "model": "AGGREGATED",
                "backtest_wape": None,
            }
        )
        monthly_revenues += _forecast_revenues(None, key, months, monthly)
        monthly_revenues += _actual_revenues(chain_history.loc[key], None, key, as_of)
    return trends, monthly_revenues
