"""Pure-ASGI middleware (not BaseHTTPMiddleware, which breaks context variables and streaming).

Order, outermost first:  SecurityHeaders -> RequestContext -> TrustedHost -> router
so that EVERY response, including 400 bad-host and 500 crash responses, carries the
security headers and the request ID.
"""
from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.context import request_id_var
from app.core.errors import internal_error_response

access_logger = logging.getLogger("app.request")
error_logger = logging.getLogger("app.errors")

_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{8,64}")


class RequestContextMiddleware:
    """Request ID, safe access log, and the last-resort 500 handler."""

    # Paths under these prefixes never contain secrets, so they can be logged as-is.
    SAFE_PATH_PREFIXES = ("/assets/",)

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        supplied = Headers(scope=scope).get("x-request-id")
        request_id = supplied if supplied and _VALID_REQUEST_ID.fullmatch(supplied) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                message.setdefault("headers", [])
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            try:
                await self.app(scope, receive, send_with_request_id)
            except Exception:
                # Full details go to the log only; the client gets a generic body.
                error_logger.exception("Unhandled error while processing request")
                if response_started:
                    raise  # too late to change the response; let the server close the connection
                status = 500
                await internal_error_response()(scope, receive, send_with_request_id)
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            access_logger.info(
                "%s %s -> %s (%.1f ms)", scope["method"], self._loggable_path(scope), status, elapsed_ms
            )
            request_id_var.reset(token)

    def _loggable_path(self, scope: Scope) -> str:
        # Prefer the route TEMPLATE (/callbacks/{token}) over the real path (/callbacks/s3cr3t):
        # callback URLs carry per-request tokens that must not end up in logs. Query strings are never logged.
        route = scope.get("route")
        template = getattr(route, "path", None)
        if template:
            return str(template)
        path = scope.get("path", "")
        if path.startswith(self.SAFE_PATH_PREFIXES):
            return path
        return "(unmatched)"


class SecurityHeadersMiddleware:
    """Adds OWASP-recommended headers. A route that sets its own value for a header keeps it."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        hsts: bool = False,
        csp_exempt_paths: tuple[str, ...] = ("/docs", "/redoc", "/openapi.json"),
    ) -> None:
        self.app = app
        self.hsts = hsts
        self.csp_exempt_paths = csp_exempt_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        csp_exempt = path.startswith(self.csp_exempt_paths)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)

                def default(name: str, value: str) -> None:
                    if name not in headers:
                        headers[name] = value

                default("X-Content-Type-Options", "nosniff")
                default("X-Frame-Options", "DENY")
                default("Referrer-Policy", "strict-origin-when-cross-origin")
                default("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
                default("Cross-Origin-Opener-Policy", "same-origin")
                default("Cross-Origin-Resource-Policy", "same-origin")
                # API responses must not be stored by browsers or proxies (static assets set their own).
                default("Cache-Control", "no-store")
                if not csp_exempt:
                    # The Swagger UI (development only) needs scripts from a CDN, so /docs is exempt.
                    # HTML pages set their own, looser CSP per response (app/api/pages.py).
                    default("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
                if self.hsts:
                    default("Strict-Transport-Security", "max-age=31536000")
            await send(message)

        await self.app(scope, receive, send_with_headers)
