"""One attempt to POST a signed body. Never follows redirects, never reads the response body."""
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


@dataclass(frozen=True)
class Outcome:
    result: str  # delivered, http_error, gone, redirect, timed_out, connection_failed, certificate_problem, ...
    status: int | None = None
    duration_ms: int = 0


async def send(url: str, body: bytes, headers: dict[str, str], settings: Settings, *, lookup=None,
               transport=None) -> Outcome:
    started = time.monotonic()

    def outcome(result: str, status: int | None = None) -> Outcome:
        return Outcome(result, status, int((time.monotonic() - started) * 1000))

    try:
        target = addresses.parse(url, settings)
        found = await asyncio.to_thread(addresses.resolve, target, lookup)
    except addresses.AddressError as exc:
        return outcome(exc.category)
    try:
        async with asyncio.timeout(TOTAL_SECONDS):  # a slow drip cannot keep the worker
            status = await _post(target, found[:MAX_ADDRESSES], body, headers, transport)
    except (TimeoutError, httpx2.TimeoutException):
        return outcome("timed_out")
    except Exception as exc:  # anything a strange server can provoke is a failed attempt, never a crash
        return outcome("certificate_problem" if _is_certificate(exc) else "connection_failed")
    if 200 <= status < 300:
        return outcome("delivered", status)
    if status == 410:
        return outcome("gone", status)
    return outcome("redirect" if 300 <= status < 400 else "http_error", status)


async def _post(target: addresses.Target, found: list[str], body: bytes, headers: dict[str, str],
                transport) -> int:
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
                         "user-agent": "CrawPay-Webhooks/1"},
                extensions={"sni_hostname": target.host})  # TLS checks the certificate against the NAME
            try:
                response = await client.send(request, stream=True)
            except httpx2.ConnectError as exc:
                if number < len(found) and not _is_certificate(exc):
                    continue
                raise
            await response.aclose()
            return response.status_code
    raise httpx2.ConnectError("No address to connect to.")


def _is_certificate(exc: BaseException | None) -> bool:
    for _ in range(10):
        if exc is None:
            break
        if isinstance(exc, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(exc):
            return True
        exc = exc.__cause__ or exc.__context__
    return False
