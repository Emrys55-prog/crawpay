"""An organization's merchant clients.

Every function takes organization_id from the caller's session and filters on it, so one organization
can never reach another's client. Nothing here commits.
"""
from __future__ import annotations

from urllib.parse import urlsplit

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services.auth.db import one, rows, run, scalar
from app.services.clients import credentials

OVERLAP_HOURS = 24

_SELECT = (
    "SELECT id, name, website_url, environment, api_key_id, status, created_at, updated_at,"
    " credentials_rotated_at, last_used_at,"
    " IF(previous_secret_expires_at > NOW(), previous_secret_expires_at, NULL) AS old_secret_expires_at"
    " FROM clients"
)


def get(db: Session, organization_id: int, client_id: int) -> dict:
    row = one(db, f"{_SELECT} WHERE id = :i AND organization_id = :o", i=client_id, o=organization_id)
    if row is None:
        raise _not_found()
    return dict(row)


def search(db: Session, organization_id: int, *, status: str | None, environment: str | None,
           page: int, per_page: int) -> tuple[list[dict], int]:
    where, params = ["organization_id = :o"], {"o": organization_id}
    if status:
        where.append("status = :s")
        params["s"] = status
    if environment:
        where.append("environment = :e")
        params["e"] = environment
    clause = f" WHERE {' AND '.join(where)}"
    total = scalar(db, f"SELECT COUNT(*) FROM clients{clause}", **params)
    found = rows(db, f"{_SELECT}{clause} ORDER BY name, id LIMIT :n OFFSET :k",
                 n=per_page, k=(page - 1) * per_page, **params)
    return [dict(r) for r in found], total


def create(db: Session, organization_id: int, name: str, website_url: str | None,
           environment: str) -> tuple[int, str]:
    """Returns the new id and the secret. This is the only time the secret exists in readable form."""
    website_url = _checked_url(website_url, environment)
    secret = credentials.new_secret(environment)
    try:
        client_id = run(db, "INSERT INTO clients (organization_id, name, website_url, environment, api_key_id,"
                            " api_secret_hash) VALUES (:o, :n, :w, :e, :k, :h)",
                        o=organization_id, n=name, w=website_url, e=environment,
                        k=credentials.new_key_id(environment), h=credentials.secret_hash(secret)).lastrowid
    except IntegrityError:
        db.rollback()
        raise _name_taken() from None
    return client_id, secret


def update(db: Session, organization_id: int, client_id: int, changes: dict) -> list[str]:
    """`changes` holds only the fields the caller sent. Column names come from this fixed list."""
    client = _lock(db, organization_id, client_id)
    if "name" in changes and changes["name"] is None:
        raise AppError(422, "VALIDATION_ERROR", "name cannot be empty.")
    if "website_url" in changes:
        changes["website_url"] = _checked_url(changes["website_url"], client["environment"])
    fields = [f for f in ("name", "website_url") if f in changes]
    if not fields:
        return []
    try:
        run(db, f"UPDATE clients SET {', '.join(f'{f} = :{f}' for f in fields)}"
                " WHERE id = :i AND organization_id = :o",
            i=client_id, o=organization_id, **{f: changes[f] for f in fields})
    except IntegrityError:
        db.rollback()
        raise _name_taken() from None
    return fields


def set_status(db: Session, organization_id: int, client_id: int, status: str) -> bool:
    """True if it changed."""
    if _lock(db, organization_id, client_id)["status"] == status:
        return False
    run(db, "UPDATE clients SET status = :s WHERE id = :i AND organization_id = :o",
        s=status, i=client_id, o=organization_id)
    return True


def rotate(db: Session, organization_id: int, client_id: int, keep_old_secret: bool) -> str:
    """Issues a new secret. Only ONE old secret is kept: rotating again drops the one before it."""
    client = _lock(db, organization_id, client_id)
    secret = credentials.new_secret(client["environment"])
    # MySQL applies SET from left to right: the old hash must be copied before it is overwritten.
    keep = (f"previous_secret_hash = api_secret_hash,"
            f" previous_secret_expires_at = NOW() + INTERVAL {OVERLAP_HOURS} HOUR"
            if keep_old_secret else "previous_secret_hash = NULL, previous_secret_expires_at = NULL")
    run(db, f"UPDATE clients SET {keep}, api_secret_hash = :h, credentials_rotated_at = NOW()"
            " WHERE id = :i AND organization_id = :o",
        h=credentials.secret_hash(secret), i=client_id, o=organization_id)
    return secret


def revoke_old_secret(db: Session, organization_id: int, client_id: int) -> bool:
    """True if an old secret was still usable."""
    live = _lock(db, organization_id, client_id)["old_secret_live"]
    run(db, "UPDATE clients SET previous_secret_hash = NULL, previous_secret_expires_at = NULL"
            " WHERE id = :i AND organization_id = :o", i=client_id, o=organization_id)
    return bool(live)


def _lock(db: Session, organization_id: int, client_id: int):
    row = one(db, "SELECT environment, status, previous_secret_expires_at > NOW() AS old_secret_live FROM clients"
                  " WHERE id = :i AND organization_id = :o FOR UPDATE",
              i=client_id, o=organization_id)
    if row is None:
        raise _not_found()
    return row


def _checked_url(value: str | None, environment: str) -> str | None:
    """The address is stored for people to read. MPESA APP does not fetch it."""
    if not value:
        return None
    try:
        parts = urlsplit(value)
        valid = (parts.scheme in ("http", "https") and bool(parts.hostname)
                 and parts.username is None and parts.password is None)
        parts.port  # raises ValueError for a port that is not a number or out of range
    except ValueError:
        valid = False
    if not valid:
        raise AppError(422, "INVALID_WEBSITE_URL", "Enter a web address such as https://shop.example.com.")
    if environment == "production" and parts.scheme != "https":
        raise AppError(422, "HTTPS_REQUIRED", "A production client's website must use https.")
    return value


def _not_found() -> AppError:
    return AppError(404, "NOT_FOUND", "Client not found.")


def _name_taken() -> AppError:
    return AppError(409, "NAME_UNAVAILABLE", "A client with that name already exists.")
