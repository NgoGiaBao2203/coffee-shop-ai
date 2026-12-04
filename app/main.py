import logging
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api import forecasts
from app.config import get_settings
from app.db import get_engine
from app.errors import ApiError, ErrorCode
from app.schemas import ErrorResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)


def _error(status: HTTPStatus, code: ErrorCode, message: str) -> JSONResponse:
    body = ErrorResponse(code=code, message=message).model_dump(by_alias=True)
    return JSONResponse(status_code=status, content=body)


def create_app() -> FastAPI:
    production = get_settings().app_env == "production"
    app = FastAPI(
        title="Coffee Shop AI Forecasting",
        version="1.0.0",
        docs_url=None if production else "/docs",
        redoc_url=None,
        openapi_url=None if production else "/openapi.json",
    )
    app.include_router(forecasts.router)

    @app.exception_handler(ApiError)
    def api_error(_: Request, exc: ApiError):
        return _error(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    def validation_error(_: Request, exc: RequestValidationError):
        fields = ", ".join(str(e["loc"][-1]) for e in exc.errors())
        return _error(
            HTTPStatus.BAD_REQUEST, ErrorCode.INVALID_REQUEST, f"Invalid request: {fields}"
        )

    @app.exception_handler(Exception)
    def unexpected_error(_: Request, exc: Exception):
        logger.error("Unhandled error", exc_info=exc)
        return _error(
            HTTPStatus.INTERNAL_SERVER_ERROR,
            ErrorCode.INTERNAL_SERVER_ERROR,
            "Internal server error",
        )

    @app.get("/health", tags=["health"])
    def health():
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "UP"}

    return app


app = create_app()
