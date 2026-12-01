import secrets

from fastapi import Depends, Security
from fastapi.security import APIKeyHeader

from app.config import Settings, get_settings
from app.errors import ApiError

api_key_header = APIKeyHeader(name="X-API-KEY", auto_error=False)


def require_api_key(
    api_key: str | None = Security(api_key_header),
    settings: Settings = Depends(get_settings),
) -> None:
    """Service-to-service auth. Only the backend may call this service."""
    expected = settings.api_key.get_secret_value()
    if api_key is None or not secrets.compare_digest(api_key.encode(), expected.encode()):
        raise ApiError(401, "ER002", "Missing or invalid X-API-KEY")
