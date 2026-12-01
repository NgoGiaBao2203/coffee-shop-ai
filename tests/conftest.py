"""Unit tests never touch a real database: point settings at a fake URL before `app` is imported."""

import os

import pytest

UNIT_API_KEY = "unit-test-key-0123456789"

os.environ["DATABASE_URL"] = "postgresql+psycopg2://unit:unit@unit-host:5432/unit_db"
os.environ["API_KEY"] = UNIT_API_KEY
os.environ["APP_ENV"] = "dev"


@pytest.fixture
def fresh_settings():
    """Re-read settings from the environment for one test, then restore the cache."""
    from app.config import get_settings

    get_settings.cache_clear()
    yield get_settings
    get_settings.cache_clear()
