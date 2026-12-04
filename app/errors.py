from enum import StrEnum
from http import HTTPStatus


class ErrorCode(StrEnum):
    """Same codes as coffee-shop-be `ResponseCode`, so the backend can pass them through as-is."""

    UNAUTHORIZED = "ER002"
    NOT_FOUND = "ER004"
    CONFLICT = "ER005"
    INVALID_REQUEST = "ER008"
    INTERNAL_SERVER_ERROR = "ER500"


class ApiError(Exception):
    """Base for errors the API returns to the client. Subclasses fix the status and code."""

    status: HTTPStatus
    code: ErrorCode

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class UnauthorizedError(ApiError):
    status = HTTPStatus.UNAUTHORIZED
    code = ErrorCode.UNAUTHORIZED


class NotFoundError(ApiError):
    status = HTTPStatus.NOT_FOUND
    code = ErrorCode.NOT_FOUND


class ConflictError(ApiError):
    status = HTTPStatus.CONFLICT
    code = ErrorCode.CONFLICT
