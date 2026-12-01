from functools import lru_cache
from pathlib import Path

from sqlalchemy import Engine, create_engine

from app.config import get_settings

SCHEMA_FILE = Path(__file__).resolve().parent.parent / "sql" / "001_ai_schema.sql"


@lru_cache
def get_engine() -> Engine:
    return create_engine(
        get_settings().database_url.get_secret_value(),
        pool_pre_ping=True,
        pool_size=3,
        max_overflow=2,
    )


def init_schema(engine: Engine) -> None:
    """Create the `ai` schema and its tables. Safe to run more than once."""
    with engine.begin() as conn:
        conn.exec_driver_sql(SCHEMA_FILE.read_text(encoding="utf-8"))
