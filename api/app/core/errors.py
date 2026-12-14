"""One error format for the whole API (B2):

    {"error": {"status": 404, "code": "not_found", "message": "...",
               "details": [...] | null, "request_id": "..."}}
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import request_id_var

logger = logging.getLogger(__name__)

DEFAULT_CODES = {
    400: "invalid_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    429: "too_many_requests",
    500: "internal_error",
    503: "service_unavailable",
}


class ApiError(Exception):
    """Raise anywhere in the API to answer with the common error format."""

    def __init__(self, status_code: int, code: str, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


def error_response(status: int, code: str, message: str, details: Any = None) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse(
        status_code=status,
        headers=headers,
        content={"error": {
            "status": status,
            "code": code,
            "message": message,
            "details": details,
            "request_id": request_id_var.get(),
        }},
    )


async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
    return error_response(exc.status_code, exc.code, exc.message, exc.details)


async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = DEFAULT_CODES.get(exc.status_code, "error")
    message = exc.detail if isinstance(exc.detail, str) else code.replace("_", " ")
    return error_response(exc.status_code, code, message)


async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    """Invalid input is 400 (as the statement's tables say), not FastAPI's 422."""
    details = [
        {"field": ".".join(str(p) for p in err["loc"] if p != "body"), "message": err["msg"]}
        for err in exc.errors()
    ]
    return error_response(400, "invalid_request", "Some parameters are not valid", details)


async def _database_unavailable(_: Request, exc: Exception) -> JSONResponse:
    """The database did not answer (for example a replica set without a primary).
    The client gets a clear, retryable 503 instead of a generic 500."""
    logger.error("database unavailable", extra={"error": f"{type(exc).__name__}: {exc}"[:300]})
    return error_response(503, "database_unavailable", "The database is not available right now; try again shortly")


async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error")
    return error_response(500, "internal_error", "Unexpected error")


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _unhandled)
    try:
        from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError
    except ImportError:  # in-memory only installs
        return
    for error in (ConnectionFailure, ServerSelectionTimeoutError):
        app.add_exception_handler(error, _database_unavailable)
