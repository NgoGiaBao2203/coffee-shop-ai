"""Turn daily sales into weekly series, and weekly forecasts back into calendar months."""

from datetime import date, timedelta

import numpy as np
import pandas as pd

DAYS_PER_WEEK = 7


def weekly_series(daily: pd.Series, as_of: date) -> np.ndarray:
    """Aggregate revenue into 7-day buckets, the last one ending the day before `as_of`.

    `daily` is revenue indexed by sale date. Days without sales count as zero. The oldest bucket
    is dropped when the item's first sale falls in the middle of it.
    """
    daily = daily[daily.index < as_of]
    if daily.empty:
        return np.array([], dtype=float)
    end = as_of - timedelta(days=1)
    ages = np.array([(end - day).days for day in daily.index])
    buckets = ages // DAYS_PER_WEEK
    totals = np.zeros(buckets.max() + 1)
    np.add.at(totals, buckets, daily.to_numpy(dtype=float))
    values = totals[::-1]
    first_bucket_is_partial = ages.max() % DAYS_PER_WEEK != DAYS_PER_WEEK - 1
    if first_bucket_is_partial and len(values) > 1:
        values = values[1:]
    return values


def first_of_next_month(day: date) -> date:
    return (day.replace(day=1) + timedelta(days=32)).replace(day=1)


def forecast_months(as_of: date, horizon_months: int) -> list[date]:
    """The next `horizon_months` calendar months that are entirely in the future."""
    month = as_of if as_of.day == 1 else first_of_next_month(as_of)
    months = []
    for _ in range(horizon_months):
        months.append(month)
        month = first_of_next_month(month)
    return months


def weeks_needed(as_of: date, months: list[date]) -> int:
    days = (first_of_next_month(months[-1]) - as_of).days
    return -(-days // DAYS_PER_WEEK)


def weekly_to_monthly(weekly: np.ndarray, as_of: date, months: list[date]) -> list[float]:
    """Spread each forecast week evenly over its days, then sum the days of each month."""
    daily = np.repeat(weekly / DAYS_PER_WEEK, DAYS_PER_WEEK)
    totals = []
    for month in months:
        start = (month - as_of).days
        stop = (first_of_next_month(month) - as_of).days
        totals.append(float(daily[start:stop].sum()))
    return totals
