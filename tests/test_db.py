from unittest.mock import MagicMock

from app import db


def test_get_engine_uses_configured_url(monkeypatch):
    create = MagicMock()
    monkeypatch.setattr(db, "create_engine", create)
    db.get_engine.cache_clear()
    try:
        assert db.get_engine() is create.return_value
        assert create.call_args.args == ("postgresql+psycopg2://unit:unit@unit-host:5432/unit_db",)
        assert create.call_args.kwargs["pool_pre_ping"] is True
    finally:
        db.get_engine.cache_clear()
