from datetime import date
from unittest.mock import MagicMock

import pytest

from app import cli
from app.seed.synthetic import SeedError, SeedPlan
from app.services.forecast_service import RunInProgressError

PLAN = SeedPlan(invoices=[{"id": 1}, {"id": 2}], details=[{"id": 1}], scenarios={"latte": "UP"})


@pytest.fixture
def engine(monkeypatch):
    engine = MagicMock()
    engine.url.host, engine.url.port, engine.url.database = "db-host", 5432, "coffee"
    monkeypatch.setattr(cli, "get_engine", lambda: engine)
    return engine


@pytest.fixture
def seed_mocks(monkeypatch):
    mocks = MagicMock()
    mocks.load_catalog.return_value = (["variant"], {"shop": "profile"})
    mocks.build_plan.return_value = PLAN
    mocks.count_seeded.return_value = 7
    mocks.purge.return_value = 7
    for name in ("load_catalog", "build_plan", "insert_plan", "count_seeded", "purge"):
        monkeypatch.setattr(cli.synthetic, name, getattr(mocks, name))
    monkeypatch.setattr(cli, "today", lambda settings: date(2026, 12, 1))
    return mocks


# =========================================================================
# init-db
# =========================================================================
def test_init_db(engine, monkeypatch, capsys):
    init_schema = MagicMock()
    monkeypatch.setattr(cli, "init_schema", init_schema)
    assert cli.main(["init-db"]) == 0
    init_schema.assert_called_once_with(engine)
    assert "db-host:5432/coffee" in capsys.readouterr().out


# =========================================================================
# seed
# =========================================================================
def test_seed_dry_run_writes_nothing(engine, seed_mocks, capsys):
    assert cli.main(["seed", "--days", "30"]) == 0
    seed_mocks.build_plan.assert_called_once_with(
        ["variant"], {"shop": "profile"}, date(2026, 11, 30), 30
    )
    seed_mocks.insert_plan.assert_not_called()
    out = capsys.readouterr().out
    assert "2026-11-01 .. 2026-11-30" in out
    assert "Invoices        : 2 (1 lines)" in out
    assert "Dry run" in out


def test_seed_confirm_inserts(engine, seed_mocks, capsys):
    assert cli.main(["seed", "--confirm"]) == 0
    seed_mocks.insert_plan.assert_called_once_with(
        engine.begin.return_value.__enter__.return_value, PLAN
    )
    assert "Inserted" in capsys.readouterr().out


def test_seed_error_is_reported(engine, seed_mocks, capsys):
    seed_mocks.load_catalog.side_effect = SeedError("No active drinks")
    assert cli.main(["seed"]) == 1
    assert "No active drinks" in capsys.readouterr().out


def test_seed_is_blocked_in_production(engine, seed_mocks, monkeypatch, fresh_settings, capsys):
    monkeypatch.setenv("APP_ENV", "production")
    fresh_settings.cache_clear()
    assert cli.main(["seed", "--confirm"]) == 1
    seed_mocks.insert_plan.assert_not_called()
    assert "disabled" in capsys.readouterr().out


@pytest.mark.parametrize("days", ["27", "731"])
def test_seed_rejects_days_out_of_range(days):
    with pytest.raises(SystemExit) as exc:
        cli.main(["seed", "--days", days])
    assert exc.value.code == 2


# =========================================================================
# purge-seed
# =========================================================================
def test_purge_dry_run_only_counts(engine, seed_mocks, capsys):
    assert cli.main(["purge-seed"]) == 0
    seed_mocks.purge.assert_not_called()
    assert "Synthetic invoices: 7" in capsys.readouterr().out


def test_purge_confirm_deletes(engine, seed_mocks, capsys):
    assert cli.main(["purge-seed", "--confirm"]) == 0
    seed_mocks.purge.assert_called_once()
    assert "Deleted 7" in capsys.readouterr().out


# =========================================================================
# train
# =========================================================================
@pytest.mark.parametrize(("status", "code"), [("SUCCESS", 0), ("FAILED", 1)])
def test_train_returns_status(engine, monkeypatch, capsys, status, code):
    job = MagicMock(run_id="run-1")
    job.execute.return_value = status
    start = MagicMock(return_value=job)
    monkeypatch.setattr(cli, "start_run", start)

    assert cli.main(["train", "--horizon", "2", "--as-of", "2026-10-01"]) == code
    assert start.call_args.args[2:] == (2, date(2026, 10, 1))
    assert f"Run run-1: {status}" in capsys.readouterr().out


def test_train_while_another_runs(engine, monkeypatch, capsys):
    monkeypatch.setattr(cli, "start_run", MagicMock(side_effect=RunInProgressError))
    assert cli.main(["train"]) == 1
    assert "already in progress" in capsys.readouterr().out
