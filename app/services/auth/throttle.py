"""Login throttling on the login_attempts table. `key` is an email, or "mfa:<user id>"."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services.auth.db import one, run, scalar
from app.services.clients.authentication import ATTEMPT_KEY as MERCHANT_KEY

PAIR_LIMIT, IP_LIMIT, SPREAD_LIMIT, HARD_LIMIT, WINDOW_SECONDS = 5, 20, 10, 100, 900
_RECENT = "attempted_at > NOW() - INTERVAL 900 SECOND AND succeeded = 0"


def _refuse(retry_after: int = WINDOW_SECONDS) -> AppError:
    return AppError(429, "RATE_LIMITED", "Too many attempts. Try again later.",
                    headers={"Retry-After": str(retry_after)})


def begin_attempt(db: Session, key: str, ip: str) -> int:
    """Records and COMMITS the attempt before anything is verified, so parallel guesses all count."""
    attempt = run(db, "INSERT INTO login_attempts (email, ip_address) VALUES (:k, :ip)", k=key, ip=ip).lastrowid
    db.commit()

    # Failures since the last success (and, for passwords, since the last password change).
    since = scalar(db, "SELECT COALESCE(MAX(id), 0) FROM login_attempts WHERE email = :k AND succeeded = 1", k=key)
    base = ("SELECT COUNT(*) FROM login_attempts l WHERE l.email = :k AND l.succeeded = 0 AND l.id > :since"
            " AND l.attempted_at > COALESCE((SELECT password_changed_at FROM users WHERE email = :k), '2000-01-01')")
    total = scalar(db, base, k=key, since=since)
    recent = scalar(db, base + " AND l.attempted_at > NOW() - INTERVAL 900 SECOND", k=key, since=since)
    pair = scalar(db, base + " AND l.attempted_at > NOW() - INTERVAL 900 SECOND AND l.ip_address = :ip",
                  k=key, since=since, ip=ip)
    from_ip = scalar(db, f"SELECT COUNT(*) FROM login_attempts WHERE ip_address = :ip AND {_RECENT}"
                          " AND email <> :m", ip=ip, m=MERCHANT_KEY)

    wait = None
    if total > HARD_LIMIT or pair > PAIR_LIMIT or from_ip > IP_LIMIT:
        wait = WINDOW_SECONDS
    elif recent > SPREAD_LIMIT:  # many addresses hitting one account: force a growing gap
        delay = min(2 ** (recent - SPREAD_LIMIT), 60)
        gap = one(db, "SELECT TIMESTAMPDIFF(SECOND, MAX(attempted_at), NOW()) AS s FROM login_attempts"
                      " WHERE email = :k AND id < :id", k=key, id=attempt)["s"]
        if gap is not None and gap < delay:
            wait = delay
    if wait:
        # A refused request never tested a password, so it must not push the account further towards the limits.
        run(db, "DELETE FROM login_attempts WHERE id = :id", id=attempt)
        db.commit()
        raise _refuse(wait)
    return attempt


def mark_success(db: Session, attempt: int) -> None:
    run(db, "UPDATE login_attempts SET succeeded = 1 WHERE id = :id", id=attempt)
