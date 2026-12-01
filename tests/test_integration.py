"""End to end on a real PostgreSQL. Set TEST_DATABASE_URL to an EMPTY, disposable database.

The schema is built from the backend Flyway scripts, so a breaking backend migration fails here.
"""

import os
import re
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

URL = os.getenv("TEST_DATABASE_URL")
MIGRATIONS = Path(
    os.getenv(
        "BE_MIGRATIONS_DIR",
        Path(__file__).resolve().parents[2] / "coffee-shop-be/api/src/main/resources/db/migration",
    )
)
KEY = "integration-test-key-0123456789"

pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL is not set")


def _version(path: Path) -> list[int]:
    return [int(n) for n in re.match(r"V([\d.]+)__", path.name).group(1).split(".")]


@pytest.fixture(scope="module")
def client():
    os.environ.update(DATABASE_URL=URL, API_KEY=KEY, APP_ENV="dev")
    from app.config import get_settings
    from app.db import get_engine

    # Unit tests ran first with a fake DATABASE_URL
    get_settings.cache_clear()
    get_engine.cache_clear()
    engine = create_engine(URL)
    with engine.begin() as conn:
        existing = conn.execute(text("SELECT to_regclass('public.invoices')")).scalar()
        assert existing is None, "TEST_DATABASE_URL must point to an empty database"
        for script in sorted(MIGRATIONS.glob("V*.sql"), key=_version):
            conn.exec_driver_sql(script.read_text(encoding="utf-8"))
        profile = str(uuid4())
        conn.execute(
            text("INSERT INTO profiles (profile_id, email, username) VALUES (:p, 'a@b.c', 'a')"),
            {"p": profile},
        )
        for number in (1, 2):
            shop, category = str(uuid4()), str(uuid4())
            conn.execute(
                text("INSERT INTO shops (shop_id, shop_name) VALUES (:s, :n)"),
                {"s": shop, "n": f"Shop {number}"},
            )
            conn.execute(
                text("""INSERT INTO drink_categories (drink_category_id, category_name, shop_id)
                        VALUES (:c, 'Coffee', :s)"""),
                {"c": category, "s": shop},
            )
            for name in ("Espresso", "Latte", "Mocha"):
                drink = str(uuid4())
                conn.execute(
                    text("""INSERT INTO drinks (drink_id, drink_name, status, drink_category_id,
                            shop_id) VALUES (:d, :n, 1, :c, :s)"""),
                    {"d": drink, "n": name, "c": category, "s": shop},
                )
                conn.execute(
                    text("""INSERT INTO drink_details (drink_detail_id, size, price, drink_id)
                            VALUES (:i, 'M', 35000, :d)"""),
                    {"i": str(uuid4()), "d": drink},
                )

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


def test_full_flow(client):
    from app.cli import main
    from app.db import get_engine

    headers = {"X-API-KEY": KEY}
    assert main(["init-db"]) == 0
    assert main(["init-db"]) == 0
    assert client.get("/api/v1/forecasts", headers=headers).status_code == 404

    def invoice_count():
        with get_engine().connect() as conn:
            return conn.execute(text("SELECT COUNT(*) FROM invoices")).scalar()

    assert main(["seed"]) == 0
    assert invoice_count() == 0, "dry run must not write"
    assert main(["seed", "--confirm"]) == 0
    seeded = invoice_count()
    assert seeded > 0
    assert main(["seed", "--confirm"]) == 1, "seeding twice is refused"

    # A real invoice that purge-seed must keep
    with get_engine().begin() as conn:
        conn.execute(
            text("""INSERT INTO invoices (invoice_id, invoice_code, profile_id, shop_id, status,
                    total_amount) SELECT :i, 'INV-REAL', p.profile_id, s.shop_id, 0, 0
                    FROM profiles p, shops s LIMIT 1"""),
            {"i": str(uuid4())},
        )

    started = client.post("/api/v1/forecasts/runs", headers=headers, json={"horizonMonths": 3})
    assert started.status_code == 202
    run = client.get(f"/api/v1/forecasts/runs/{started.json()['runId']}", headers=headers).json()
    assert run["status"] == "SUCCESS", run
    assert run["seriesCount"] == 9  # 3 drinks x 2 shops + 3 chain rows

    chain = client.get("/api/v1/forecasts", headers=headers).json()
    assert chain["code"] == "S0001"
    assert [i["drinkName"] for i in chain["items"]] == ["Espresso", "Latte", "Mocha"]
    kinds = [p["kind"] for p in chain["items"][0]["points"]]
    assert kinds.count("FORECAST") == 3
    assert kinds.count("ACTUAL") >= 6

    with get_engine().connect() as conn:
        shop_id = str(conn.execute(text("SELECT shop_id FROM shops LIMIT 1")).scalar())
    shop = client.get(f"/api/v1/forecasts?shopId={shop_id}&itemKey=latte", headers=headers).json()
    assert len(shop["items"]) == 1
    assert shop["items"][0]["shopId"] == shop_id

    trend = chain["items"][0]["trend"]
    filtered = client.get(f"/api/v1/forecasts?trend={trend}", headers=headers).json()
    assert filtered["items"] and {i["trend"] for i in filtered["items"]} == {trend}

    assert main(["train", "--horizon", "2"]) == 0
    with get_engine().connect() as conn:
        assert (
            conn.execute(
                text("SELECT horizon_months FROM ai.forecast_runs ORDER BY started_at DESC LIMIT 1")
            ).scalar()
            == 2
        )

    assert main(["purge-seed"]) == 0
    assert invoice_count() == seeded + 1, "purge without --confirm must not delete"
    assert main(["purge-seed", "--confirm"]) == 0
    assert invoice_count() == 1
    assert main(["purge-seed", "--confirm"]) == 0, "purging twice is a no-op"
    assert invoice_count() == 1


def test_concurrent_run_is_rejected(client):
    from app.config import get_settings
    from app.db import get_engine
    from app.services.forecast_service import start_run

    job = start_run(get_engine(), get_settings())
    try:
        response = client.post("/api/v1/forecasts/runs", headers={"X-API-KEY": KEY})
        assert response.status_code == 409
        assert response.json()["code"] == "ER005"
        from app.cli import main

        assert main(["train"]) == 1
    finally:
        # No sales left after the purge above, so this run ends as FAILED and frees the lock
        assert job.execute() == "FAILED"


@pytest.mark.parametrize("headers", [{}, {"X-API-KEY": "wrong"}])
def test_api_key_is_required(client, headers):
    response = client.get("/api/v1/forecasts", headers=headers)
    assert response.status_code == 401
    assert response.json()["code"] == "ER002"


def test_invalid_horizon(client):
    response = client.post(
        "/api/v1/forecasts/runs", headers={"X-API-KEY": KEY}, json={"horizonMonths": 7}
    )
    assert response.status_code == 400
    assert response.json()["code"] == "ER008"


def test_health(client):
    assert client.get("/health").json() == {"status": "UP"}


def test_unknown_run_returns_not_found(client):
    response = client.get(f"/api/v1/forecasts/runs/{uuid4()}", headers={"X-API-KEY": KEY})
    assert response.status_code == 404
    assert response.json()["code"] == "ER004"


def test_unexpected_error_hides_details(client, monkeypatch):
    from app.data import repository
    from app.main import app

    def broken(conn):
        raise RuntimeError("secret SQL detail")

    monkeypatch.setattr(repository, "get_latest_success", broken)
    with TestClient(app, raise_server_exceptions=False) as raw:
        response = raw.get("/api/v1/forecasts", headers={"X-API-KEY": KEY})
    assert response.status_code == 500
    assert response.json() == {"code": "ER500", "message": "Internal server error"}


def test_training_error_marks_run_failed(client, monkeypatch):
    from app.config import get_settings
    from app.data import repository
    from app.db import get_engine
    from app.services import forecast_service

    def broken(*args):
        raise RuntimeError("secret SQL detail")

    monkeypatch.setattr(forecast_service, "build_forecasts", broken)
    monkeypatch.setattr(repository, "load_sales", lambda conn, as_of: None)
    job = forecast_service.start_run(get_engine(), get_settings())
    assert job.execute() == "FAILED"
    with get_engine().connect() as conn:
        run = repository.get_run(conn, job.run_id)
    assert run["error_message"] == "Training failed, see service logs"


def test_lock_is_released_when_run_cannot_be_recorded(client, monkeypatch):
    from app.config import get_settings
    from app.db import get_engine
    from app.services import forecast_service

    def broken(*args):
        raise RuntimeError("insert failed")

    monkeypatch.setattr(forecast_service.repository, "insert_run", broken)
    with pytest.raises(RuntimeError, match="insert failed"):
        forecast_service.start_run(get_engine(), get_settings())
    monkeypatch.undo()
    job = forecast_service.start_run(get_engine(), get_settings())
    assert job.execute() == "FAILED"


def test_seed_is_blocked_in_production(client, monkeypatch):
    from app.cli import main
    from app.config import get_settings

    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    try:
        assert main(["seed", "--confirm"]) == 1
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_seed_reports_missing_catalog(client):
    from app.cli import main
    from app.db import get_engine

    with get_engine().begin() as conn:
        conn.execute(text("UPDATE drinks SET status = 0"))
    try:
        assert main(["seed"]) == 1
    finally:
        with get_engine().begin() as conn:
            conn.execute(text("UPDATE drinks SET status = 1"))
