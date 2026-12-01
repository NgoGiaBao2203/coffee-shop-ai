from datetime import UTC, date, datetime
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.api import forecasts
from app.data import repository
from app.db import get_engine
from app.main import app, create_app
from app.services.forecast_service import RunInProgressError
from tests.conftest import UNIT_API_KEY

RUN_ID = UUID("00000000-0000-0000-0000-000000000001")
SHOP_ID = UUID("00000000-0000-0000-0000-000000000002")
HEADERS = {"X-API-KEY": UNIT_API_KEY}
AS_OF = date(2026, 12, 1)
FINISHED = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)
RUN = {
    "run_id": RUN_ID,
    "status": "SUCCESS",
    "as_of": AS_OF,
    "horizon_months": 3,
    "series_count": 2,
    "error_message": None,
    "started_at": FINISHED,
    "finished_at": FINISHED,
}
TREND = {
    "shop_id": None,
    "drink_id": None,
    "item_key": "latte",
    "drink_name": "Latte",
    "trend": "DOWN",
    "change_pct": -12.5,
    "model": "AGGREGATED",
    "backtest_wape": None,
}
POINT = {
    "item_key": "latte",
    "month": date(2027, 1, 1),
    "kind": "FORECAST",
    "revenue": 1000000,
    "is_partial": False,
}


@pytest.fixture
def client():
    engine = MagicMock()
    app.dependency_overrides[get_engine] = lambda: engine
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.clear()


# =========================================================================
# AUTH
# =========================================================================
@pytest.mark.parametrize("headers", [{}, {"X-API-KEY": "wrong-key"}])
def test_missing_or_wrong_api_key_is_rejected(client, headers):
    response = client.get("/api/v1/forecasts", headers=headers)
    assert response.status_code == 401
    assert response.json() == {"code": "ER002", "message": "Missing or invalid X-API-KEY"}


# =========================================================================
# POST /runs
# =========================================================================
def test_create_run_starts_job_in_background(client, monkeypatch):
    job = MagicMock(run_id=RUN_ID, as_of=AS_OF, horizon_months=2)
    start = MagicMock(return_value=job)
    monkeypatch.setattr(forecasts, "start_run", start)

    response = client.post("/api/v1/forecasts/runs", headers=HEADERS, json={"horizonMonths": 2})

    assert response.status_code == 202
    body = response.json()
    assert (body["code"], body["runId"], body["status"]) == ("S0001", str(RUN_ID), "RUNNING")
    assert start.call_args.args[2] == 2
    job.execute.assert_called_once_with()


def test_create_run_without_body_uses_default_horizon(client, monkeypatch):
    job = MagicMock(run_id=RUN_ID, as_of=AS_OF, horizon_months=3)
    start = MagicMock(return_value=job)
    monkeypatch.setattr(forecasts, "start_run", start)

    assert client.post("/api/v1/forecasts/runs", headers=HEADERS).status_code == 202
    assert start.call_args.args[2] is None


def test_create_run_while_another_runs_is_conflict(client, monkeypatch):
    monkeypatch.setattr(forecasts, "start_run", MagicMock(side_effect=RunInProgressError))
    response = client.post("/api/v1/forecasts/runs", headers=HEADERS)
    assert response.status_code == 409
    assert response.json()["code"] == "ER005"


@pytest.mark.parametrize("horizon", [0, 7, "abc"])
def test_create_run_rejects_invalid_horizon(client, horizon):
    response = client.post(
        "/api/v1/forecasts/runs", headers=HEADERS, json={"horizonMonths": horizon}
    )
    assert response.status_code == 400
    assert response.json() == {"code": "ER008", "message": "Invalid request: horizonMonths"}


# =========================================================================
# GET /runs/{runId}
# =========================================================================
def test_read_run(client, monkeypatch):
    monkeypatch.setattr(repository, "get_run", lambda conn, run_id: RUN)
    body = client.get(f"/api/v1/forecasts/runs/{RUN_ID}", headers=HEADERS).json()
    assert (body["runId"], body["status"], body["seriesCount"]) == (str(RUN_ID), "SUCCESS", 2)


def test_read_unknown_run_is_not_found(client, monkeypatch):
    monkeypatch.setattr(repository, "get_run", lambda conn, run_id: None)
    response = client.get(f"/api/v1/forecasts/runs/{RUN_ID}", headers=HEADERS)
    assert response.status_code == 404
    assert response.json()["code"] == "ER004"


def test_read_run_rejects_invalid_uuid(client):
    response = client.get("/api/v1/forecasts/runs/not-a-uuid", headers=HEADERS)
    assert response.status_code == 400
    assert response.json()["code"] == "ER008"


# =========================================================================
# GET /forecasts
# =========================================================================
def test_read_forecasts_returns_items_with_points(client, monkeypatch):
    calls = {}

    def get_trends(conn, run_id, shop_id, item_key, trend):
        calls["trends"] = (run_id, shop_id, item_key, trend)
        return [TREND]

    def get_points(conn, run_id, shop_id, item_keys):
        calls["points"] = (run_id, shop_id, item_keys)
        return [POINT]

    monkeypatch.setattr(repository, "get_latest_success", lambda conn: RUN)
    monkeypatch.setattr(repository, "get_trends", get_trends)
    monkeypatch.setattr(repository, "get_points", get_points)

    response = client.get(
        f"/api/v1/forecasts?shopId={SHOP_ID}&itemKey=latte&trend=DOWN", headers=HEADERS
    )

    assert response.status_code == 200
    body = response.json()
    assert body["runId"] == str(RUN_ID)
    assert body["items"][0]["trend"] == "DOWN"
    assert body["items"][0]["points"] == [
        {"month": "2027-01-01", "kind": "FORECAST", "revenue": 1000000.0, "isPartial": False}
    ]
    assert calls["trends"] == (RUN_ID, SHOP_ID, "latte", "DOWN")
    assert calls["points"] == (RUN_ID, SHOP_ID, ["latte"])


def test_read_forecasts_without_matches_skips_points_query(client, monkeypatch):
    points = MagicMock()
    monkeypatch.setattr(repository, "get_latest_success", lambda conn: RUN)
    monkeypatch.setattr(repository, "get_trends", lambda *args: [])
    monkeypatch.setattr(repository, "get_points", points)

    body = client.get("/api/v1/forecasts", headers=HEADERS).json()

    assert body["items"] == []
    points.assert_not_called()


def test_read_forecasts_before_any_run_is_not_found(client, monkeypatch):
    monkeypatch.setattr(repository, "get_latest_success", lambda conn: None)
    response = client.get("/api/v1/forecasts", headers=HEADERS)
    assert response.status_code == 404
    assert response.json() == {"code": "ER004", "message": "No forecast is available yet"}


def test_read_forecasts_rejects_unknown_trend(client):
    response = client.get("/api/v1/forecasts?trend=SIDEWAYS", headers=HEADERS)
    assert response.status_code == 400
    assert response.json()["code"] == "ER008"


# =========================================================================
# ERRORS, HEALTH, DOCS
# =========================================================================
def test_unexpected_error_hides_details(client, monkeypatch):
    def broken(conn):
        raise RuntimeError("secret SQL detail")

    monkeypatch.setattr(repository, "get_latest_success", broken)
    response = client.get("/api/v1/forecasts", headers=HEADERS)
    assert response.status_code == 500
    assert response.json() == {"code": "ER500", "message": "Internal server error"}


def test_health_checks_database(client, monkeypatch):
    engine = MagicMock()
    monkeypatch.setattr("app.main.get_engine", lambda: engine)
    assert client.get("/health").json() == {"status": "UP"}
    engine.connect.return_value.__enter__.return_value.execute.assert_called_once()


def test_docs_are_disabled_in_production(monkeypatch, fresh_settings):
    monkeypatch.setenv("APP_ENV", "production")
    fresh_settings.cache_clear()
    with TestClient(create_app()) as production:
        assert production.get("/docs").status_code == 404
        assert production.get("/openapi.json").status_code == 404
