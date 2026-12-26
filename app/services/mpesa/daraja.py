"""The only module that talks to Safaricom.

Nothing here logs a request, a response body, a password or a token.

The one rule that matters: a push is REFUSED only when the reply proves no prompt was sent, and NOT_SENT only
when nothing left this server. Everything unclear is UNKNOWN, because the customer may still pay.
"""
from __future__ import annotations

import base64
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx2

HOSTS = {"sandbox": "https://sandbox.safaricom.co.ke", "production": "https://api.safaricom.co.ke"}
TOKEN_PATH = "/oauth/v1/generate"
PUSH_PATH = "/mpesa/stkpush/v1/processrequest"
# The token timeout stays short: other workers wait on a database lock while one fetches.
TOKEN_TIMEOUT = httpx2.Timeout(10.0, connect=5.0)
PUSH_TIMEOUT = httpx2.Timeout(30.0, connect=5.0)
EAT = timezone(timedelta(hours=3))  # Daraja timestamps are East Africa Time; no daylight saving

ACCEPTED, REFUSED, BUSY, NOT_SENT, UNKNOWN, TOKEN_REJECTED = (
    "accepted", "refused", "busy", "not_sent", "unknown", "token_rejected")

_TOKEN_CODES = {"404.001.03", "401.002.01", "400.003.01"}
_REFUSALS_500 = ("wrong credentials", "merchant does not exist")
_BUSY_500 = "unable to lock subscriber"


class TokenError(Exception):
    """No access token. Nothing was sent to the customer."""

    def __init__(self, rejected: bool) -> None:
        super().__init__("Daraja rejected the consumer key or secret." if rejected
                         else "Daraja could not issue an access token.")
        self.rejected = rejected


@dataclass(frozen=True)
class Reply:
    outcome: str
    code: str | None = None        # ResponseCode or errorCode, for our records
    message: str | None = None     # Safaricom's text, stored for the organization; never logged
    checkout_request_id: str | None = None
    merchant_request_id: str | None = None


def password(shortcode: str, passkey: str, now: datetime | None = None) -> tuple[str, str]:
    stamp = (now or datetime.now(EAT)).astimezone(EAT).strftime("%Y%m%d%H%M%S")
    return base64.b64encode(f"{shortcode}{passkey}{stamp}".encode()).decode(), stamp


def _body(response: httpx2.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _text(value: object, limit: int) -> str | None:
    return None if value is None else str(value)[:limit]


def classify(response: httpx2.Response) -> Reply:
    data, status = _body(response), response.status_code
    error, message = _text(data.get("errorCode"), 20), _text(data.get("errorMessage"), 255)
    if error in _TOKEN_CODES or status == 401:
        return Reply(TOKEN_REJECTED, error, message)
    if status == 200:
        response_code = _text(data.get("ResponseCode"), 10)
        description = _text(data.get("ResponseDescription"), 255)
        checkout = data.get("CheckoutRequestID")
        if response_code == "0" and isinstance(checkout, str) and 0 < len(checkout) <= 100:
            return Reply(ACCEPTED, response_code, description, checkout,
                         _text(data.get("MerchantRequestID"), 100))
        if response_code not in (None, "0"):
            return Reply(REFUSED, response_code, description)
        return Reply(UNKNOWN, response_code, description)
    if error:
        lowered = (message or "").lower()
        if _BUSY_500 in lowered:
            return Reply(BUSY, error, message)
        if 400 <= status < 500 or (error == "500.001.1001" and any(t in lowered for t in _REFUSALS_500)):
            return Reply(REFUSED, error, message)
    return Reply(UNKNOWN, error, message)


class DarajaClient:
    def __init__(self, max_concurrent: int = 10, transport: httpx2.BaseTransport | None = None) -> None:
        # Redirects off and certificate checks on (the defaults are spelled out on purpose).
        self._http = httpx2.Client(transport=transport, follow_redirects=False, verify=True, trust_env=False)
        # Stops a slow Safaricom from occupying every worker thread.
        self.slots = threading.BoundedSemaphore(max_concurrent)

    def close(self) -> None:
        self._http.close()

    def fetch_token(self, environment: str, consumer_key: str, consumer_secret: str) -> tuple[str, int]:
        try:
            response = self._http.get(HOSTS[environment] + TOKEN_PATH, params={"grant_type": "client_credentials"},
                                      auth=(consumer_key, consumer_secret), timeout=TOKEN_TIMEOUT)
        except httpx2.HTTPError:
            raise TokenError(rejected=False) from None
        data = _body(response)
        token = data.get("access_token")
        if response.status_code != 200 or not isinstance(token, str) or not token:
            raise TokenError(rejected=response.status_code in (400, 401, 403))
        try:
            lifetime = int(data.get("expires_in", 3599))
        except (TypeError, ValueError):
            lifetime = 3599
        return token, max(60, min(lifetime, 3600))

    def stk_push(self, environment: str, token: str, payload: dict) -> Reply:
        try:
            response = self._http.post(HOSTS[environment] + PUSH_PATH, json=payload,
                                       headers={"Authorization": f"Bearer {token}"}, timeout=PUSH_TIMEOUT)
        except (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout):
            return Reply(NOT_SENT, message="Safaricom could not be reached.")
        except httpx2.HTTPError:
            return Reply(UNKNOWN, message="No clear answer from Safaricom.")
        return classify(response)
