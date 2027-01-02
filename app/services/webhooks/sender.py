"""One signed POST. Redirects are never followed. Error excerpts are bounded."""
from __future__ import annotations

import asyncio
import ssl
import time
from dataclasses import dataclass

import httpx2

from app.core.config import Settings
from app.services.webhooks import addresses

CONNECT_SECONDS = 5
TOTAL_SECONDS = 15
MAX_ADDRESSES = 3
MAX_RESPONSE_BYTES = 2048


@dataclass(frozen=True)
class Outcome:
    result: str  # delivered, http_error, gone, redirect, timed_out, connection_failed, certificate_problem, ...
    status: int | None = None
    duration_ms: int = 0
    response_excerpt: str | None = None


async def send(url: str, body: bytes, headers: dict[str, str], settings: Settings, *, lookup=None,
               transport=None) -> Outcome:
    started = time.monotonic()

    def outcome(result: str, status: int | None = None, excerpt: str | None = None) -> Outcome:
        return Outcome(result, status, int((time.monotonic() - started) * 1000), excerpt)

    try:
        target = addresses.parse(url, settings)
        found = await asyncio.to_thread(addresses.resolve, target, lookup)
    except addresses.AddressError as exc:
        return outcome(exc.category)
    try:
        async with asyncio.timeout(TOTAL_SECONDS):  # a slow drip cannot keep the worker
            status, excerpt = await _post(target, found[:MAX_ADDRESSES], body, headers, transport)
    except (TimeoutError, httpx2.TimeoutException):
        return outcome("timed_out")
    except Exception as exc:  # anything a strange server can provoke is a failed attempt, never a crash
        return outcome("certificate_problem" if _is_certificate(exc) else "connection_failed")
    if 200 <= status < 300:
        return outcome("delivered", status)
    if status == 410:
        return outcome("gone", status, excerpt)
    return outcome("redirect" if 300 <= status < 400 else "http_error", status, excerpt)


async def _post(target: addresses.Target, found: list[str], body: bytes, headers: dict[str, str],
                transport) -> tuple[int, str | None]:
    default = 443 if target.scheme == "https" else 80
    host_header = target.host if target.port == default else f"{target.host}:{target.port}"
    for number, address in enumerate(found, 1):
        ip = f"[{address}]" if ":" in address else address
        # A new client each time: a pooled connection could belong to another name on the same address.
        async with httpx2.AsyncClient(transport=transport, trust_env=False, follow_redirects=False,
                                      timeout=httpx2.Timeout(TOTAL_SECONDS, connect=CONNECT_SECONDS)) as client:
            request = client.build_request(
                "POST", f"{target.scheme}://{ip}:{target.port}{target.path}", content=body,
                headers={**headers, "host": host_header, "content-type": "application/json",
                         "user-agent": "CrawPay-Webhooks/1", "accept-encoding": "identity"},
                extensions={"sni_hostname": target.host})  # TLS checks the certificate against the NAME
            try:
                response = await client.send(request, stream=True)
            except httpx2.ConnectError as exc:
                if number < len(found) and not _is_certificate(exc):
                    continue
                raise
            excerpt = None
            try:
                if not 200 <= response.status_code < 300:
                    excerpt = await _error_excerpt(response)
            finally:
                await response.aclose()
            return response.status_code, excerpt
    raise httpx2.ConnectError("No address to connect to.")


async def _error_excerpt(response) -> str | None:
    """Read at most 2 KiB of uncompressed text, without delaying delivery for a slow body."""
    content_type = response.headers.get("content-type", "").split(";")[0].lower()
    if (not (content_type.startswith("text/") or content_type == "application/json"
             or content_type.endswith("+json")) or response.headers.get("content-encoding", "identity") != "identity"):
        return None
    data = bytearray()
    try:
        async with asyncio.timeout(1):
            async for chunk in response.aiter_raw():
                data.extend(chunk[:MAX_RESPONSE_BYTES - len(data)])
                if len(data) >= MAX_RESPONSE_BYTES:
                    break
    except Exception:  # an unreadable body must not change the HTTP delivery result
        return None
    return data.decode("utf-8", errors="replace") or None


def _is_certificate(exc: BaseException | None) -> bool:
    for _ in range(10):
        if exc is None:
            break
        if isinstance(exc, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(exc):
            return True
        exc = exc.__cause__ or exc.__context__
    return False
