from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy import Engine

from app.api.dependencies import require_api_key
from app.config import Settings, get_settings
from app.data import repository
from app.db import get_engine
from app.errors import ConflictError, NotFoundError
from app.forecasting.trend import Trend
from app.schemas import ForecastResponse, ItemForecast, MonthlyRevenue, RunRequest, RunResponse
from app.services.forecast_service import RunInProgressError, start_run

router = APIRouter(
    prefix="/api/forecasts", tags=["forecasts"], dependencies=[Depends(require_api_key)]
)


@router.post("/runs", status_code=202, response_model=RunResponse)
def create_run(
    background: BackgroundTasks,
    request: RunRequest | None = None,
    engine: Engine = Depends(get_engine),
    settings: Settings = Depends(get_settings),
):
    try:
        job = start_run(engine, settings, request.horizon_months if request else None)
    except RunInProgressError as exc:
        raise ConflictError("A forecast run is already in progress") from exc
    background.add_task(job.execute)
    return RunResponse(
        message="Forecast run started",
        forecast_run_id=job.forecast_run_id,
        status="RUNNING",
        as_of=job.as_of,
        horizon_months=job.horizon_months,
    )


@router.get("/runs/{forecast_run_id}", response_model=RunResponse)
def read_run(forecast_run_id: UUID, engine: Engine = Depends(get_engine)):
    with engine.connect() as conn:
        run = repository.get_run(conn, forecast_run_id)
    if run is None:
        raise NotFoundError("Forecast run not found")
    return RunResponse(**run)


@router.get("", response_model=ForecastResponse)
def read_forecasts(
    shopId: UUID | None = None,  # noqa: N803 - query names follow the backend camelCase
    drinkKey: str | None = None,  # noqa: N803
    trend: Trend | None = None,
    engine: Engine = Depends(get_engine),
):
    """Latest successful forecast. Omit `shopId` for the whole chain."""
    with engine.connect() as conn:
        run = repository.get_latest_success(conn)
        if run is None:
            raise NotFoundError("No forecast is available yet")
        rows = repository.get_trends(
            conn, run["forecast_run_id"], shopId, drinkKey, trend.value if trend else None
        )
        keys = [row["drink_key"] for row in rows]
        monthly_revenues: dict[str, list[MonthlyRevenue]] = {}
        for revenue in (
            repository.get_monthly_revenues(conn, run["forecast_run_id"], shopId, keys)
            if keys
            else []
        ):
            monthly_revenues.setdefault(revenue["drink_key"], []).append(MonthlyRevenue(**revenue))
    return ForecastResponse(
        forecast_run_id=run["forecast_run_id"],
        as_of=run["as_of"],
        finished_at=run["finished_at"],
        items=[
            ItemForecast(**row, monthly_revenues=monthly_revenues.get(row["drink_key"], []))
            for row in rows
        ],
    )
