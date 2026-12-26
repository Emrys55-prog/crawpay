"""One Daraja access token per organization and environment, encrypted in the database.

Asking Daraja for a new token cancels the previous one, so workers must share it. A row lock lets only one
of them refresh at a time. Uses its own short database session, never the request's.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.services.auth.db import one, run
from app.services.mpesa.credentials import OrganizationCredentialService
from app.services.mpesa.daraja import DarajaClient
from app.services.security.encryption import EncryptionError, EncryptionService, context

REFRESH_MARGIN_SECONDS = 300
_SELECT = ("SELECT token_enc, expires_at > NOW() + INTERVAL :margin SECOND AS fresh FROM daraja_tokens"
           " WHERE organization_id = :o AND environment = :e")


def _usable(row: dict | None, encryption: EncryptionService, ctx: str, rejected: str | None) -> str | None:
    if not row or not row["token_enc"] or not row["fresh"]:
        return None
    try:
        token = encryption.decrypt(row["token_enc"], ctx)
    except EncryptionError:  # e.g. an old key was removed: simply fetch again
        return None
    return None if token == rejected else token


def get_token(client: DarajaClient, encryption: EncryptionService, organization_id: int, environment: str,
              *, rejected: str | None = None) -> str:
    """`rejected` is a token Daraja just refused. Raises TokenError or CredentialsNotFoundError."""
    ctx = context(organization_id, environment, "access_token")
    params = {"o": organization_id, "e": environment}
    with Session(get_engine()) as db:
        token = _usable(one(db, _SELECT, margin=REFRESH_MARGIN_SECONDS, **params), encryption, ctx, rejected)
        if token:
            return token
        db.rollback()
        run(db, "INSERT IGNORE INTO daraja_tokens (organization_id, environment) VALUES (:o, :e)", **params)
        db.commit()
        row = one(db, _SELECT + " FOR UPDATE", margin=REFRESH_MARGIN_SECONDS, **params)
        token = _usable(row, encryption, ctx, rejected)  # another worker may have refreshed while we waited
        if token:
            return token
        secrets = OrganizationCredentialService(db, encryption).get_for_daraja(organization_id, environment)
        token, lifetime = client.fetch_token(environment, secrets["consumer_key"], secrets["consumer_secret"])
        run(db, "UPDATE daraja_tokens SET token_enc = :t, expires_at = NOW() + INTERVAL :s SECOND"
                " WHERE organization_id = :o AND environment = :e",
            t=encryption.encrypt(token, ctx), s=lifetime, **params)
        db.commit()
        return token


def forget(db: Session, organization_id: int, environment: str | None = None) -> None:
    """Drop cached tokens (credentials changed or organization erased). Does not commit."""
    extra = " AND environment = :e" if environment else ""
    run(db, f"DELETE FROM daraja_tokens WHERE organization_id = :o{extra}",
        o=organization_id, **({"e": environment} if environment else {}))
