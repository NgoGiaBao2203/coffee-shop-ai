from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from environment variables or `.env`."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: SecretStr
    api_key: SecretStr = Field(min_length=16)
    app_env: str = "dev"
    timezone: str = "Asia/Ho_Chi_Minh"
    horizon_months: int = Field(default=3, ge=1, le=6)
    trend_threshold_pct: float = Field(default=5.0, gt=0)
    keep_runs: int = Field(default=12, ge=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
