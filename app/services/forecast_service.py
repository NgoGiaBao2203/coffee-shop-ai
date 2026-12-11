"""Run one training batch. A Postgres advisory lock keeps two batches from overlapping."""

import logging
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, Engine, text

from app.config import Settings
from app.data import repository
from app.services.forecast_builder import build_forecasts

logger = logging.getLogger(__name__)

LOCK_KEY = 815_204_001


class RunInProgressError(Exception):
    pass


def today(settings: Settings) -> date:
    return datetime.now(ZoneInfo(settings.timezone)).date()


@dataclass
class ForecastJob:
    forecast_run_id: UUID
    as_of: date
    horizon_months: int
    engine: Engine
    settings: Settings
    lock: Connection

    def execute(self) -> str:
        """Train and store the results atomically. Returns the final run status."""
        try:
            with self.engine.begin() as conn:
                sales = repository.load_sales(conn, self.as_of)
                drinks = repository.load_active_drinks(conn)
            trends, monthly_revenues = build_forecasts(
                sales, drinks, self.as_of, self.horizon_months, self.settings.trend_threshold_pct
            )
            if not trends:
                return self._fail("No paid sales found for any active drink")
            with self.engine.begin() as conn:
                repository.save_results(conn, self.forecast_run_id, trends, monthly_revenues)
                repository.finish_run(conn, self.forecast_run_id, "SUCCESS", len(trends))
                repository.delete_old_runs(conn, self.settings.keep_runs)
            logger.info("Forecast run %s stored %d trends", self.forecast_run_id, len(trends))
            return "SUCCESS"
        except Exception:
            logger.exception("Forecast run %s failed", self.forecast_run_id)
            # Details stay in the log: exception text can contain SQL and data
            return self._fail("Training failed, see service logs")
        finally:
            _release(self.lock)

    def _fail(self, message: str) -> str:
        with self.engine.begin() as conn:
            repository.finish_run(conn, self.forecast_run_id, "FAILED", error=message)
        return "FAILED"


def _release(lock: Connection) -> None:
    try:
        lock.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
        lock.commit()
    finally:
        lock.close()


def start_run(
    engine: Engine, settings: Settings, horizon_months: int | None = None, as_of: date | None = None
) -> ForecastJob:
    horizon = horizon_months or settings.horizon_months
    as_of = as_of or today(settings)
    lock = engine.connect()
    try:
        locked = lock.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}).scalar()
        lock.commit()
        if not locked:
            raise RunInProgressError
        forecast_run_id = uuid4()
        try:
            with engine.begin() as conn:
                repository.insert_run(conn, forecast_run_id, as_of, horizon)
        except Exception:
            _release(lock)
            raise
    except Exception:
        lock.close()
        raise
    return ForecastJob(forecast_run_id, as_of, horizon, engine, settings, lock)
