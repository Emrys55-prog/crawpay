"""One consistent JSON error format for the whole API.

    {"success": false,
     "message": "Human readable summary",
     "error": {"code": "MACHINE_READABLE_CODE", "request_id": "...", "details": [...]}}

Rules:
  * Clients never see exception text, SQL, paths or stack traces. Those go to the log only.
  * Validation errors NEVER echo the submitted value (it may be a phone number or a secret).
  * Raise AppError from services/routes for expected failures; anything else becomes a 500.
"""
from __future__ import annotations

import http
import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.context import request_id_var

logger = logging.getLogger("app.errors")

_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHENTICATED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    503: "SERVICE_UNAVAILABLE",
}


class AppError(Exception):
    """An expected, client-safe failure. `message` is shown to the client: keep it free of internals."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        details: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers


def error_body(code: str, message: str, details: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code}
    request_id = request_id_var.get()
    if request_id != "-":
        error["request_id"] = request_id
    if details:
        error["details"] = details
    return {"success": False, "message": message, "error": error}


def internal_error_response() -> JSONResponse:
    return JSONResponse(
        error_body("INTERNAL_ERROR", "An unexpected error occurred. Quote the request ID if you contact support."),
        status_code=500,
    )


async def _app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    if exc.status_code >= 500:
        # Message only: the code that raised it logs the underlying cause with its traceback.
        logger.error("%s: %s", exc.code, exc.message)
    return JSONResponse(
        error_body(exc.code, exc.message, exc.details), status_code=exc.status_code, headers=exc.headers
    )


async def _http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    status = exc.status_code
    code = _CODES.get(status, "INTERNAL_ERROR" if status >= 500 else "HTTP_ERROR")
    if status >= 500:
        logger.error("HTTP %s raised: %s", status, exc.detail)
        message = "The service could not complete the request."
    else:
        try:
            message = http.HTTPStatus(status).phrase
        except ValueError:
            message = "Request failed."
    # exc.headers keeps things like "Allow" on a 405 and "WWW-Authenticate" on a 401.
    return JSONResponse(error_body(code, message), status_code=status, headers=getattr(exc, "headers", None))


async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    details = [
        # Only WHERE and WHY. The "input" value pydantic offers is deliberately dropped.
        {"loc": [str(part) for part in err.get("loc", ())], "message": err.get("msg", "Invalid value"), "type": err.get("type", "invalid")}
        for err in exc.errors()
    ]
    logger.info("Validation failed on fields: %s", ", ".join(".".join(d["loc"]) for d in details))
    return JSONResponse(error_body("VALIDATION_ERROR", "The request is not valid.", details), status_code=422)


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_handler)
    # Unhandled exceptions are caught one level further out, in RequestContextMiddleware,
    # so that even those 500 responses carry the request ID and security headers.
