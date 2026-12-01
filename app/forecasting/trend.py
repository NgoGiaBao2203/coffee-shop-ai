from enum import StrEnum

RECENT_WEEKS = 8


class Trend(StrEnum):
    UP = "UP"
    DOWN = "DOWN"
    STABLE = "STABLE"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


def classify(
    recent_daily: float, forecast_daily: float, threshold_pct: float
) -> tuple[Trend, float | None]:
    """Compare the average forecast day with the average recent day."""
    if recent_daily <= 0:
        return Trend.INSUFFICIENT_DATA, None
    change = (forecast_daily - recent_daily) / recent_daily * 100
    if change > threshold_pct:
        return Trend.UP, change
    if change < -threshold_pct:
        return Trend.DOWN, change
    return Trend.STABLE, change
