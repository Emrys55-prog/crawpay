"""Identifies the merchant behind a request from its HTTP Basic credential (RFC 7617).

Correct credentials are never rate limited: a 256-bit secret cannot be guessed, and refusing them would
let someone sharing the address (or a misconfigured proxy that makes everyone share one) block a merchant.
"""
from __future__ import annotations

import base64
import binascii
import logging
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services.auth.db import one, run, scalar
from app.services.clients import credentials

logger = logging.getLogger("app.merchant")

# Rows in login_attempts under this key. Dashboard login limits leave them out.
ATTEMPT_KEY = "merchant:auth"
FAILURE_LIMIT, WINDOW_SECONDS = 20, 900
MAX_HEADER = 512


@dataclass(frozen=True)
class Merchant:
    client_id: int
    organization_id: int
    environment: str
    name: str


def parse_basic(header: str | None) -> tuple[str, str] | None:
    if not header or len(header) > MAX_HEADER:
        return None
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        decoded = base64.b64decode(encoded.strip(), validate=True).decode("ascii")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    key_id, separator, secret = decoded.partition(":")
    if not separator or not secret or credentials.KEY_ID.fullmatch(key_id) is None:
        return None
    return key_id, secret


def authenticate(db: Session, header: str | None, ip: str, realm: str, environment: str) -> Merchant:
    """Raises 401, 403 or 429. Commits only its own bookkeeping."""
    parsed = parse_basic(header)
    row = None
    if parsed:
        row = one(db, "SELECT c.id, c.organization_id, c.environment, c.name, c.api_key_id, c.api_secret_hash,"
                      " IF(c.previous_secret_expires_at > NOW(), c.previous_secret_hash, NULL) AS previous_hash,"
                      " c.status, o.status AS organization_status"
                      " FROM clients c JOIN organizations o ON o.id = c.organization_id WHERE c.api_key_id = :k",
                  k=parsed[0])
    valid = parsed is not None and credentials.matches(
        parsed[1], row["api_secret_hash"] if row else credentials.NO_SECRET, row["previous_hash"] if row else None)
    # A key of the other environment is answered exactly like an unknown key.
    if not (valid and row is not None and row["api_key_id"] == parsed[0] and row["environment"] == environment):
        raise _refused(db, header, ip, realm, parsed[0] if parsed else None)
    if row["status"] != "active":
        raise AppError(403, "CLIENT_DISABLED", "This client is disabled.")
    if row["organization_status"] != "active":
        raise AppError(403, "ORGANIZATION_INACTIVE", "This organization is not active.")
    # At most one write a minute. updated_at is kept: using a client does not change it.
    run(db, "UPDATE clients SET last_used_at = NOW(), updated_at = updated_at WHERE id = :i"
            " AND (last_used_at IS NULL OR last_used_at <= NOW() - INTERVAL 60 SECOND)", i=row["id"])
    db.commit()
    return Merchant(client_id=row["id"], organization_id=row["organization_id"],
                    environment=row["environment"], name=row["name"])


def _refused(db: Session, header: str | None, ip: str, realm: str, key_id: str | None) -> AppError:
    challenge = {"WWW-Authenticate": f'Basic realm="{realm}", charset="UTF-8"'}
    if header is None:  # nothing was tried
        return AppError(401, "INVALID_CREDENTIALS", "Send your API key ID and secret.", headers=challenge)
    failures = scalar(db, "SELECT COUNT(*) FROM login_attempts WHERE ip_address = :ip AND email = :k"
                          f" AND attempted_at > NOW() - INTERVAL {WINDOW_SECONDS} SECOND",
                      ip=ip, k=ATTEMPT_KEY)
    if failures >= FAILURE_LIMIT:  # not recorded, so a flood cannot grow the table without end
        return AppError(429, "RATE_LIMITED", "Too many failed attempts. Try again later.",
                        headers={"Retry-After": str(WINDOW_SECONDS)})
    run(db, "INSERT INTO login_attempts (email, ip_address) VALUES (:k, :ip)", k=ATTEMPT_KEY, ip=ip)
    db.commit()
    # The key ID is public and already checked against its pattern. The header and secret are never logged.
    logger.warning("Merchant authentication failed for key %s from %s", key_id or "(unreadable)", ip)
    return AppError(401, "INVALID_CREDENTIALS", "The API key ID or secret is wrong.", headers=challenge)
