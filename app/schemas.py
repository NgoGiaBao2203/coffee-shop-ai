"""API contract. camelCase and a code/message envelope, matching the Java backend."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.forecasting.trend import Trend

SUCCESS_CODE = "S0001"


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class ApiResponse(CamelModel):
    code: str = SUCCESS_CODE
    message: str = "Success"


class ErrorResponse(CamelModel):
    code: str
    message: str


class RunRequest(CamelModel):
    horizon_months: int | None = Field(default=None, ge=1, le=6)


class RunResponse(ApiResponse):
    forecast_run_id: UUID
    status: str
    as_of: date
    horizon_months: int
    trend_count: int = 0
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class MonthlyRevenue(CamelModel):
    month_start: date
    value_type: str
    revenue: float
    is_partial: bool


class ItemForecast(CamelModel):
    shop_id: UUID | None
    drink_id: UUID | None
    drink_key: str
    drink_name: str
    trend: Trend
    change_pct: float | None
    model: str
    backtest_wape: float | None
    monthly_revenues: list[MonthlyRevenue]


class ForecastResponse(ApiResponse):
    forecast_run_id: UUID
    as_of: date
    finished_at: datetime
    items: list[ItemForecast]
