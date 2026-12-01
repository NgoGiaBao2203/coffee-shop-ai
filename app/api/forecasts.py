from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy import Engine

from app.api.dependencies import require_api_key
from app.config import Settings, get_settings
from app.data import repository
from app.db import get_engine
from app.errors import ApiError
from app.forecasting.trend import Trend
from app.schemas import ForecastResponse, ItemForecast, MonthPoint, RunRequest, RunResponse
from app.services.forecast_service import RunInProgressError, start_run

router = APIRouter(
    prefix="/api/v1/forecasts", tags=["forecasts"], dependencies=[Depends(require_api_key)]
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
        raise ApiError(409, "ER005", "A forecast run is already in progress") from exc
    background.add_task(job.execute)
    return RunResponse(
        message="Forecast run started",
        run_id=job.run_id,
        status="RUNNING",
        as_of=job.as_of,
        horizon_months=job.horizon_months,
    )


@router.get("/runs/{run_id}", response_model=RunResponse)
def read_run(run_id: UUID, engine: Engine = Depends(get_engine)):
    with engine.connect() as conn:
        run = repository.get_run(conn, run_id)
    if run is None:
        raise ApiError(404, "ER004", "Forecast run not found")
    return RunResponse(**run)


@router.get("", response_model=ForecastResponse)
def read_forecasts(
    shopId: UUID | None = None,  # noqa: N803 - query names follow the backend camelCase
    itemKey: str | None = None,  # noqa: N803
    trend: Trend | None = None,
    engine: Engine = Depends(get_engine),
):
    """Latest successful forecast. Omit `shopId` for the whole chain."""
    with engine.connect() as conn:
        run = repository.get_latest_success(conn)
        if run is None:
            raise ApiError(404, "ER004", "No forecast is available yet")
        rows = repository.get_trends(
            conn, run["run_id"], shopId, itemKey, trend.value if trend else None
        )
        keys = [row["item_key"] for row in rows]
        points: dict[str, list[MonthPoint]] = {}
        for point in repository.get_points(conn, run["run_id"], shopId, keys) if keys else []:
            points.setdefault(point["item_key"], []).append(MonthPoint(**point))
    return ForecastResponse(
        run_id=run["run_id"],
        as_of=run["as_of"],
        generated_at=run["finished_at"],
        items=[ItemForecast(**row, points=points.get(row["item_key"], [])) for row in rows],
    )
