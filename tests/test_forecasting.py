from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from app.forecasting import series as ts
from app.forecasting.arima import forecast_all
from app.forecasting.trend import Trend, classify
from app.seed.synthetic import build_plan
from app.services.forecast_builder import build_forecasts, drink_key

AS_OF = date(2026, 12, 1)


def daily(start: date, values: list[float]) -> pd.Series:
    return pd.Series(values, index=[start + timedelta(days=i) for i in range(len(values))])


def test_weekly_series_ends_before_as_of_and_fills_gaps():
    sales = daily(AS_OF - timedelta(days=21), [1.0] * 7 + [0.0] * 7 + [2.0] * 7 + [99.0])
    assert ts.weekly_series(sales, AS_OF).tolist() == [7.0, 0.0, 14.0]


def test_weekly_series_drops_partial_first_week():
    sales = daily(AS_OF - timedelta(days=10), [1.0] * 10)
    assert ts.weekly_series(sales, AS_OF).tolist() == [7.0]


def test_forecast_months_skip_the_running_month():
    assert ts.forecast_months(date(2026, 12, 15), 2) == [date(2027, 1, 1), date(2027, 2, 1)]
    assert ts.forecast_months(AS_OF, 1) == [AS_OF]


def test_weekly_to_monthly_keeps_daily_rate():
    months = ts.forecast_months(AS_OF, 3)
    weekly = np.full(ts.weeks_needed(AS_OF, months), 70.0)
    assert ts.weekly_to_monthly(weekly, AS_OF, months) == pytest.approx([310.0, 310.0, 280.0])


@pytest.mark.parametrize(
    ("forecast", "expected"), [(110, Trend.UP), (90, Trend.DOWN), (103, Trend.STABLE)]
)
def test_classify(forecast, expected):
    assert classify(100, forecast, 5)[0] == expected


def test_classify_without_recent_sales():
    assert classify(0, 10, 5) == (Trend.INSUFFICIENT_DATA, None)


def test_short_and_empty_series_are_safe():
    result = forecast_all([np.array([10.0, 20.0]), np.zeros(26)], 5)
    assert result[0].model == "MEAN"
    assert result[0].values.tolist() == [15.0] * 5
    assert result[1].values.tolist() == [0.0] * 5
    assert forecast_all([], 5) == []


def test_forecast_follows_clear_trends_and_is_never_negative():
    rng = np.random.default_rng(1)
    up = np.linspace(100, 400, 26) + rng.normal(0, 8, 26)
    down = np.linspace(400, 40, 26) + rng.normal(0, 8, 26)
    rising, falling = forecast_all([up, down], 16)
    assert rising.values.mean() > up[-8:].mean()
    assert falling.values.mean() < down[-8:].mean()
    assert (falling.values >= 0).all()


def test_drink_key_ignores_case_and_spacing():
    assert drink_key("  Cà  Phê Sữa ") == drink_key("cà phê sữa")


def test_synthetic_scenarios_are_detected_and_chain_equals_sum_of_shops():
    names = ["a-up", "b-down", "c-stable"]
    variants = [
        {"shop_id": shop, "drink_name": name, "drink_detail_id": f"{shop}-{name}", "price": 30000}
        for shop in ("s1", "s2")
        for name in names
    ]
    plan = build_plan(variants, {"s1": "p", "s2": "p"}, AS_OF - timedelta(days=1), 183)
    invoices = {i["invoice_id"]: i for i in plan.invoices}
    sales = pd.DataFrame(
        {
            "shop_id": invoices[d["invoice_id"]]["shop_id"],
            "drink_name": d["drink_detail_id"].split("-", 1)[1],
            "sale_date": invoices[d["invoice_id"]]["created_at"].date(),
            "revenue": d["unit_price"],
        }
        for d in plan.details
    )
    drinks = pd.DataFrame(
        {"shop_id": v["shop_id"], "drink_id": v["drink_detail_id"], "drink_name": v["drink_name"]}
        for v in variants
    )

    trends, monthly_revenues = build_forecasts(sales, drinks, AS_OF, 3, 5)

    chain = {t["drink_key"]: t["trend"] for t in trends if t["shop_id"] is None}
    assert chain == {"a-up": "UP", "b-down": "DOWN", "c-stable": "STABLE"}
    frame = pd.DataFrame(monthly_revenues)
    forecast = frame[frame["value_type"] == "FORECAST"]
    shops = (
        forecast[forecast["shop_id"].notna()].groupby(["drink_key", "month_start"])["revenue"].sum()
    )
    total = forecast[forecast["shop_id"].isna()].set_index(["drink_key", "month_start"])["revenue"]
    assert total.sort_index().to_numpy() == pytest.approx(shops.to_numpy(), abs=0.05)


def test_drink_no_longer_sold_is_not_forecast():
    sales = pd.DataFrame(
        [{"shop_id": "s", "drink_name": "old", "sale_date": date(2026, 11, 1), "revenue": 1}]
    )
    drinks = pd.DataFrame([{"shop_id": "s", "drink_id": "d", "drink_name": "new"}])
    assert build_forecasts(sales, drinks, AS_OF, 3, 5) == ([], [])


def test_weekly_series_without_sales_before_as_of():
    assert ts.weekly_series(daily(AS_OF, [5.0, 5.0]), AS_OF).size == 0


@pytest.mark.parametrize("error", [ValueError("bad"), np.linalg.LinAlgError("singular")])
def test_arima_failure_falls_back_to_naive(monkeypatch, error):
    def broken(*args, **kwargs):
        raise error

    monkeypatch.setattr("app.forecasting.arima.ARIMA", broken)
    [result] = forecast_all([np.full(26, 70.0)], 4)
    assert result.model == "NAIVE"
    assert result.values.tolist() == [70.0] * 4


def test_new_item_is_insufficient_data_for_shop_and_chain():
    sales = pd.DataFrame(
        {
            "shop_id": "s",
            "drink_name": "Latte",
            "sale_date": AS_OF - timedelta(days=d),
            "revenue": 1,
        }
        for d in range(1, 30)
    )
    drinks = pd.DataFrame([{"shop_id": "s", "drink_id": "d", "drink_name": "Latte"}])
    trends, _ = build_forecasts(sales, drinks, AS_OF, 3, 5)
    assert [(t["shop_id"], t["trend"], t["change_pct"]) for t in trends] == [
        ("s", "INSUFFICIENT_DATA", None),
        (None, "INSUFFICIENT_DATA", None),
    ]
    assert trends[0]["model"] == "MEAN"


def test_build_forecasts_without_data():
    empty = pd.DataFrame(columns=["shop_id", "drink_name", "sale_date", "revenue"])
    drinks = pd.DataFrame([{"shop_id": "s", "drink_id": "d", "drink_name": "Latte"}])
    assert build_forecasts(empty, drinks, AS_OF, 3, 5) == ([], [])
