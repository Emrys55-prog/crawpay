"""TOTP (RFC 6238) second factor with single-use recovery codes."""
from __future__ import annotations

import secrets
import time

import pyotp
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services.auth.db import one, run
from app.services.auth.sessions import digest
from app.services.security.encryption import EncryptionService, user_context

FIELD = "totp_secret"
RECOVERY_CODES = 10


def state(db: Session, user_id: int):
    return one(db, "SELECT totp_secret_enc, confirmed_at, last_used_step FROM user_mfa WHERE user_id = :u", u=user_id)


def enrolled(db: Session, user_id: int) -> bool:
    row = state(db, user_id)
    return row is not None and row["confirmed_at"] is not None


def enrol(db: Session, enc: EncryptionService, user_id: int, email: str, issuer: str) -> tuple[str, str]:
    if enrolled(db, user_id):
        raise AppError(409, "MFA_ALREADY_ENROLLED", "A second factor is already set up.")
    secret = pyotp.random_base32()
    run(db, "REPLACE INTO user_mfa (user_id, totp_secret_enc) VALUES (:u, :s)",
        u=user_id, s=enc.encrypt(secret, user_context(user_id, FIELD)))
    return secret, pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=issuer)


def verify_code(db: Session, enc: EncryptionService, user_id: int, code: str) -> bool:
    row = state(db, user_id)
    if row is None:
        return False
    totp = pyotp.TOTP(enc.decrypt(row["totp_secret_enc"], user_context(user_id, FIELD)))
    now = int(time.time()) // 30
    for step in (now - 1, now, now + 1):
        if secrets.compare_digest(totp.at(step * 30).encode(), code.encode()):
            # The condition makes each time step usable once, even by parallel requests.
            return run(db, "UPDATE user_mfa SET last_used_step = :s WHERE user_id = :u AND last_used_step < :s",
                       s=step, u=user_id).rowcount == 1
    return False


def confirm(db: Session, user_id: int) -> list[str]:
    run(db, "UPDATE user_mfa SET confirmed_at = NOW() WHERE user_id = :u", u=user_id)
    return new_recovery_codes(db, user_id)


def new_recovery_codes(db: Session, user_id: int) -> list[str]:
    run(db, "DELETE FROM mfa_recovery_codes WHERE user_id = :u", u=user_id)
    codes = [secrets.token_hex(16) for _ in range(RECOVERY_CODES)]  # 128 bits each
    for code in codes:
        run(db, "INSERT INTO mfa_recovery_codes (user_id, code_hash) VALUES (:u, :h)", u=user_id, h=digest(code))
    return codes


def use_recovery_code(db: Session, user_id: int, code: str) -> bool:
    return run(db, "UPDATE mfa_recovery_codes SET used_at = NOW()"
                   " WHERE user_id = :u AND code_hash = :h AND used_at IS NULL",
               u=user_id, h=digest(code.strip().lower())).rowcount == 1


def remove(db: Session, user_id: int) -> None:
    run(db, "DELETE FROM user_mfa WHERE user_id = :u", u=user_id)
    run(db, "DELETE FROM mfa_recovery_codes WHERE user_id = :u", u=user_id)
