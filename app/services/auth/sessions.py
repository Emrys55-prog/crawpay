"""Server-side sessions. The cookie holds a random token; the database holds only its SHA-256."""
from __future__ import annotations

import hashlib
import hmac
import secrets

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError
from app.services.auth.db import one, run
from app.services.auth.rbac import MAY_SIGN_IN_SQL

PENDING_MINUTES = 10  # time allowed to finish the second factor


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def csrf_token(settings: Settings, token: str) -> str:
    key = settings.csrf_key.get_secret_value().encode()
    if len(key) < 32:
        raise AppError(503, "AUTH_NOT_CONFIGURED", "Authentication is not configured.")
    return hmac.new(key, token.encode(), hashlib.sha256).hexdigest()


def create(db: Session, settings: Settings, user_id: int, *, ip: str, user_agent: str,
           pending: bool, mfa_verified: bool = False) -> str:
    token = secrets.token_urlsafe(32)
    seconds = PENDING_MINUTES * 60 if pending else settings.session_absolute_hours * 3600
    run(db,
        "INSERT INTO sessions (id, user_id, ip_address, user_agent, expires_at, password_confirmed_at, mfa_verified_at)"
        " VALUES (:id, :u, :ip, :ua, NOW() + INTERVAL :s SECOND, NOW(), IF(:m, NOW(), NULL))",
        id=digest(token), u=user_id, ip=ip[:45], ua=user_agent[:255], s=seconds, m=int(mfa_verified))
    return token


def load(db: Session, settings: Settings, token: str):
    """The live session joined to its user and organization, or None. Also slides the idle window."""
    row = one(db,
        "SELECT s.id AS session_id, s.mfa_verified_at, u.id AS user_id, u.organization_id, u.name, u.email, o.status AS org_status,"
        " TIMESTAMPDIFF(SECOND, s.last_activity, NOW()) AS idle,"
        " TIMESTAMPDIFF(SECOND, s.password_confirmed_at, NOW()) AS confirmed_age"
        " FROM sessions s JOIN users u ON u.id = s.user_id"
        " LEFT JOIN organizations o ON o.id = u.organization_id"
        " WHERE s.id = :id AND s.expires_at > NOW() AND u.status = 'active'"
        f" AND {MAY_SIGN_IN_SQL}",
        id=digest(token))
    if row is None:
        return None
    limit = settings.session_platform_idle_minutes if row["organization_id"] is None else settings.session_idle_minutes
    if row["idle"] >= limit * 60:
        run(db, "DELETE FROM sessions WHERE id = :id", id=row["session_id"])
        db.commit()
        return None
    if row["idle"] >= 60:  # at most one write a minute per session
        run(db, "UPDATE sessions SET last_activity = NOW() WHERE id = :id", id=row["session_id"])
        db.commit()
    return row


def revoke(db: Session, session_id: str) -> None:
    run(db, "DELETE FROM sessions WHERE id = :id", id=session_id)


def revoke_user(db: Session, user_id: int) -> None:
    run(db, "DELETE FROM sessions WHERE user_id = :u", u=user_id)
