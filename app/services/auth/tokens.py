"""One-time setup and reset links."""
from __future__ import annotations

import secrets

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services.auth.db import one, run
from app.services.auth.rbac import MAY_SIGN_IN_SQL
from app.services.auth.sessions import digest

LIFETIME_HOURS = 24


def issue(db: Session, user_id: int, purpose: str, created_by: int | None) -> str:
    """Returns the token once. Only its hash is stored; older unused tokens stop working."""
    run(db, "UPDATE user_tokens SET used_at = NOW() WHERE user_id = :u AND used_at IS NULL", u=user_id)
    token = secrets.token_urlsafe(32)
    run(db, "INSERT INTO user_tokens (user_id, token_hash, purpose, created_by, expires_at)"
            " VALUES (:u, :h, :p, :c, NOW() + INTERVAL 24 HOUR)",
        u=user_id, h=digest(token), p=purpose, c=created_by)
    return token


def invalid() -> AppError:
    return AppError(400, "INVALID_TOKEN", "This link is invalid or has expired.")


def peek(db: Session, token: str):
    row = one(db,
        "SELECT t.id, t.user_id, t.purpose, u.email, u.name, u.organization_id FROM user_tokens t"
        " JOIN users u ON u.id = t.user_id LEFT JOIN organizations o ON o.id = u.organization_id"
        " WHERE t.token_hash = :h AND t.used_at IS NULL AND t.expires_at > NOW() AND u.status = 'active'"
        f" AND {MAY_SIGN_IN_SQL}", h=digest(token))
    if row is None:
        raise invalid()
    return row


def consume(db: Session, token_id: int) -> None:
    if run(db, "UPDATE user_tokens SET used_at = NOW() WHERE id = :i AND used_at IS NULL", i=token_id).rowcount != 1:
        raise invalid()
