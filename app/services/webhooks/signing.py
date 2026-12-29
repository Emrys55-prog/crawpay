"""Standard Webhooks signatures: https://github.com/standard-webhooks/standard-webhooks"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

PREFIX = "whsec_"


def new_secret() -> str:
    return PREFIX + base64.b64encode(secrets.token_bytes(32)).decode()


def new_event_id() -> str:
    return "msg_" + secrets.token_hex(16)


def headers(secret_list: list[str], event_id: str, timestamp: int, body: bytes) -> dict[str, str]:
    """One signature per secret, so both work while a secret is being rotated."""
    signed = f"{event_id}.{timestamp}.".encode() + body
    signatures = []
    for secret in secret_list:
        key = base64.b64decode(secret.removeprefix(PREFIX))
        signatures.append("v1," + base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode())
    return {"webhook-id": event_id, "webhook-timestamp": str(timestamp), "webhook-signature": " ".join(signatures)}
