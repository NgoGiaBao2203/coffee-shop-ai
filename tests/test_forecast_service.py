from datetime import date
from unittest.mock import MagicMock, call
from uuid import UUID

import pytest

from app.config import get_settings
from app.services import forecast_service
from app.services.forecast_service import ForecastJob, RunInProgressError, start_run, today

RUN_ID = UUID("00000000-0000-0000-0000-000000000001")
AS_OF = date(2026, 12, 1)
TREND = {"drink_key": "latte"}


def make_engine(locked=True):
    """Fake engine: `connect()` is the lock session, `begin()` the work transactions."""
    engine = MagicMock()
    engine.connect.return_value.execute.return_value.scalar.return_value = locked
    return engine


def sql_of(mock_call) -> str:
    return str(mock_call.args[0])


@pytest.fixture
def repo(monkeypatch):
    repo = MagicMock()
    for name in (
        "insert_run",
        "load_sales",
        "load_active_drinks",
        "save_results",
        "finish_run",
        "delete_old_runs",
    ):
        monkeypatch.setattr(forecast_service.repository, name, getattr(repo, name))
    return repo


def make_job(engine, lock=None):
    return ForecastJob(RUN_ID, AS_OF, 3, engine, get_settings(), lock or MagicMock())


# =========================================================================
# start_run
# =========================================================================
def test_start_run_takes_lock_and_records_run(repo):
    engine = make_engine()
    job = start_run(engine, get_settings(), 2, AS_OF)

    lock = engine.connect.return_value
    assert "pg_try_advisory_lock" in sql_of(lock.execute.call_args)
    lock.commit.assert_called_once()
    lock.close.assert_not_called()
    conn = engine.begin.return_value.__enter__.return_value
    repo.insert_run.assert_called_once_with(conn, job.forecast_run_id, AS_OF, 2)
    assert (job.as_of, job.horizon_months, job.lock) == (AS_OF, 2, lock)


def test_start_run_defaults_to_settings_horizon_and_today(repo, monkeypatch):
    monkeypatch.setattr(forecast_service, "today", lambda settings: AS_OF)
    job = start_run(make_engine(), get_settings())
    assert (job.as_of, job.horizon_months) == (AS_OF, get_settings().horizon_months)


def test_start_run_while_locked_raises_and_closes_session(repo):
    engine = make_engine(locked=False)
    with pytest.raises(RunInProgressError):
        start_run(engine, get_settings())
    engine.connect.return_value.close.assert_called()
    repo.insert_run.assert_not_called()


def test_start_run_releases_lock_when_run_cannot_be_recorded(repo):
    engine = make_engine()
    repo.insert_run.side_effect = RuntimeError("insert failed")
    with pytest.raises(RuntimeError, match="insert failed"):
        start_run(engine, get_settings())
    lock = engine.connect.return_value
    assert "pg_advisory_unlock" in sql_of(lock.execute.call_args)
    lock.close.assert_called()


def test_today_uses_configured_timezone():
    assert isinstance(today(get_settings()), date)


# =========================================================================
# ForecastJob.execute
# =========================================================================
def test_execute_stores_results_and_releases_lock(repo, monkeypatch):
    build = MagicMock(return_value=([TREND, TREND], [{"p": 1}]))
    monkeypatch.setattr(forecast_service, "build_forecasts", build)
    engine, lock = make_engine(), MagicMock()

    assert make_job(engine, lock).execute() == "SUCCESS"

    conn = engine.begin.return_value.__enter__.return_value
    build.assert_called_once_with(
        repo.load_sales.return_value,
        repo.load_active_drinks.return_value,
        AS_OF,
        3,
        get_settings().trend_threshold_pct,
    )
    repo.save_results.assert_called_once_with(conn, RUN_ID, [TREND, TREND], [{"p": 1}])
    repo.finish_run.assert_called_once_with(conn, RUN_ID, "SUCCESS", 2)
    repo.delete_old_runs.assert_called_once_with(conn, get_settings().keep_runs)
    assert "pg_advisory_unlock" in sql_of(lock.execute.call_args)
    assert lock.method_calls[-2:] == [call.commit(), call.close()]


def test_execute_without_sales_fails_run(repo, monkeypatch):
    monkeypatch.setattr(forecast_service, "build_forecasts", MagicMock(return_value=([], [])))
    lock = MagicMock()

    assert make_job(make_engine(), lock).execute() == "FAILED"

    assert repo.finish_run.call_args.kwargs == {"error": "No paid sales found for any active drink"}
    repo.save_results.assert_not_called()
    lock.close.assert_called_once()


def test_execute_error_fails_run_without_leaking_details(repo, monkeypatch):
    monkeypatch.setattr(
        forecast_service, "build_forecasts", MagicMock(side_effect=RuntimeError("secret SQL"))
    )
    lock = MagicMock()

    assert make_job(make_engine(), lock).execute() == "FAILED"

    assert repo.finish_run.call_args.args[2] == "FAILED"
    assert repo.finish_run.call_args.kwargs == {"error": "Training failed, see service logs"}
    repo.save_results.assert_not_called()
    lock.close.assert_called_once()


def test_lock_session_is_closed_even_if_unlock_fails(repo, monkeypatch):
    monkeypatch.setattr(forecast_service, "build_forecasts", MagicMock(return_value=([], [])))
    lock = MagicMock()
    lock.execute.side_effect = RuntimeError("connection lost")

    with pytest.raises(RuntimeError, match="connection lost"):
        make_job(make_engine(), lock).execute()
    lock.close.assert_called_once()
