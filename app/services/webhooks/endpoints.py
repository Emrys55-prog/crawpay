"""An organization's webhook settings and delivery history.

Every function takes organization_id from the caller's session (or the merchant's API key) and filters on it.
Nothing here commits, and nothing here sends: the worker does.
"""
from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError
from app.services.auth.db import one, rows, run, scalar
from app.services.clients import registry
from app.services.security.encryption import EncryptionService, context
from app.services.webhooks import addresses, delivery, events, signing

OVERLAP_HOURS = 24
TESTS_PER_MINUTE = 5
RESENDS_PER_MINUTE = 30

_VIEW = ("SELECT url, is_active, disabled_reason, created_at, updated_at,"
         " IF(previous_secret_expires_at > NOW(), previous_secret_expires_at, NULL) AS old_secret_expires_at"
         " FROM merchant_webhooks WHERE organization_id = :o AND client_id = :c")
_LIST = ("SELECT id, event_id, event, status, attempts, last_http_status, last_error, next_attempt_at,"
         " delivered_at, created_at FROM webhook_deliveries")


def get(db: Session, organization_id: int, client_id: int) -> dict | None:
    registry.get(db, organization_id, client_id)  # 404 for another organization's client
    row = one(db, _VIEW, o=organization_id, c=client_id)
    if row:
        row["is_active"] = bool(row["is_active"])
    return row


def _lock(db: Session, organization_id: int, client_id: int, *, required: bool = True) -> dict | None:
    registry.get(db, organization_id, client_id)
    row = one(db, "SELECT id, is_active FROM merchant_webhooks WHERE organization_id = :o AND client_id = :c"
                  " FOR UPDATE", o=organization_id, c=client_id)
    if row is None and required:
        raise AppError(404, "NOT_FOUND", "This client has no webhook.")
    return row


def save(db: Session, settings: Settings, encryption: EncryptionService, organization_id: int, client_id: int,
         url: str) -> str | None:
    """Creates or moves the endpoint and turns it on. Returns the secret only when it is new."""
    client = registry.get(db, organization_id, client_id)
    if client["environment"] != settings.payment_environment:
        raise AppError(409, "WRONG_ENVIRONMENT", f"This is the {settings.payment_environment} site.")
    try:
        addresses.resolve(addresses.parse(url, settings))
    except addresses.AddressError as exc:
        raise AppError(422, "INVALID_WEBHOOK_URL", str(exc)) from None
    existing = _lock(db, organization_id, client_id, required=False)
    if existing:
        run(db, "UPDATE merchant_webhooks SET url = :u, is_active = 1, disabled_reason = NULL WHERE id = :i",
            u=url, i=existing["id"])
        return None
    secret = signing.new_secret()
    encrypted = encryption.encrypt(secret, context(organization_id, client["environment"], delivery.SECRET_FIELD))
    try:
        run(db, "INSERT INTO merchant_webhooks (organization_id, client_id, url, signing_secret_enc, key_version)"
                " VALUES (:o, :c, :u, :s, :v)", o=organization_id, c=client_id, u=url, s=encrypted,
            v=encryption.version_of(encrypted))
    except IntegrityError:
        db.rollback()
        raise AppError(409, "CONFLICT", "The webhook was just saved. Try again.") from None
    return secret


def set_active(db: Session, organization_id: int, client_id: int, active: bool) -> bool:
    """True if it changed. Turning off gives up on whatever was waiting."""
    webhook = _lock(db, organization_id, client_id)
    if bool(webhook["is_active"]) == active:
        return False
    run(db, "UPDATE merchant_webhooks SET is_active = :a, disabled_reason = :r WHERE id = :i",
        a=int(active), r=None if active else "turned_off", i=webhook["id"])
    if not active:
        delivery.end(db, "webhook_id", webhook["id"], "webhook_off")
    return True


def rotate(db: Session, encryption: EncryptionService, organization_id: int, client_id: int,
           keep_old_secret: bool) -> str:
    webhook = _lock(db, organization_id, client_id)
    environment = registry.get(db, organization_id, client_id)["environment"]
    secret = signing.new_secret()
    encrypted = encryption.encrypt(secret, context(organization_id, environment, delivery.SECRET_FIELD))
    # MySQL applies SET from left to right: the old secret is copied before it is overwritten.
    keep = (f"previous_secret_enc = signing_secret_enc, previous_secret_expires_at = NOW() + INTERVAL "
            f"{OVERLAP_HOURS} HOUR" if keep_old_secret
            else "previous_secret_enc = NULL, previous_secret_expires_at = NULL")
    run(db, f"UPDATE merchant_webhooks SET {keep}, signing_secret_enc = :s, key_version = :v WHERE id = :i",
        s=encrypted, v=encryption.version_of(encrypted), i=webhook["id"])
    return secret


def revoke_old_secret(db: Session, organization_id: int, client_id: int) -> None:
    webhook = _lock(db, organization_id, client_id)
    run(db, "UPDATE merchant_webhooks SET previous_secret_enc = NULL, previous_secret_expires_at = NULL"
            " WHERE id = :i", i=webhook["id"])


def send_test(db: Session, organization_id: int, client_id: int) -> int:
    webhook = _lock(db, organization_id, client_id)
    _require_on(webhook)
    recent = scalar(db, "SELECT COUNT(*) FROM webhook_deliveries WHERE webhook_id = :w AND event = 'webhook.test'"
                        " AND created_at > NOW() - INTERVAL 60 SECOND", w=webhook["id"])
    if recent >= TESTS_PER_MINUTE:
        raise AppError(429, "TOO_MANY_REQUESTS", "Wait a minute before sending more tests.",
                       headers={"Retry-After": "60"})
    payload = events.body("webhook.test", {"message": "This is a test from CrawPay."})
    return run(db, "INSERT INTO webhook_deliveries (organization_id, client_id, webhook_id, event, event_id,"
                   " payload, next_attempt_at) VALUES (:o, :c, :w, 'webhook.test', :u, :p, NOW())",
               o=organization_id, c=client_id, w=webhook["id"], u=signing.new_event_id(), p=payload).lastrowid


def resend(db: Session, organization_id: int, client_id: int, delivery_id: int) -> None:
    """Same id and body, a fresh set of attempts. Only for a delivery that is finished."""
    webhook = _lock(db, organization_id, client_id)
    _require_on(webhook)
    row = one(db, "SELECT status FROM webhook_deliveries WHERE id = :i AND organization_id = :o"
                  " AND client_id = :c FOR UPDATE", i=delivery_id, o=organization_id, c=client_id)
    if row is None:
        raise AppError(404, "NOT_FOUND", "Delivery not found.")
    if row["status"] not in ("DELIVERED", "EXHAUSTED"):
        raise AppError(409, "ALREADY_WAITING", "This delivery is still being tried.")
    busy = scalar(db, "SELECT COUNT(*) FROM webhook_deliveries WHERE webhook_id = :w AND status = 'PENDING'",
                  w=webhook["id"])
    if busy >= RESENDS_PER_MINUTE:
        raise AppError(429, "TOO_MANY_REQUESTS", "Wait until the waiting deliveries are sent.",
                       headers={"Retry-After": "60"})
    run(db, "UPDATE webhook_deliveries SET status = 'PENDING', attempts = 0, last_error = NULL,"
            " last_http_status = NULL, last_response_enc = NULL, delivered_at = NULL, next_attempt_at = NOW() WHERE id = :i", i=delivery_id)


def _require_on(webhook: dict) -> None:
    if not webhook["is_active"]:
        raise AppError(409, "WEBHOOK_OFF", "Turn the webhook on first.")


def history(db: Session, organization_id: int, client_id: int, *, status: str | None, page: int,
            per_page: int) -> tuple[list[dict], int]:
    where, params = ["organization_id = :o", "client_id = :c"], {"o": organization_id, "c": client_id}
    if status:
        where.append("status = :s")
        params["s"] = status
    clause = f" WHERE {' AND '.join(where)}"
    total = scalar(db, f"SELECT COUNT(*) FROM webhook_deliveries{clause}", **params)
    found = rows(db, f"{_LIST}{clause} ORDER BY id DESC LIMIT :n OFFSET :k",
                 n=per_page, k=(page - 1) * per_page, **params)
    return found, total


def detail(db: Session, organization_id: int, client_id: int, delivery_id: int) -> dict:
    row = one(db, f"{_LIST} WHERE id = :i AND organization_id = :o AND client_id = :c",
              i=delivery_id, o=organization_id, c=client_id)
    if row is None:
        raise AppError(404, "NOT_FOUND", "Delivery not found.")
    row["payload"] = scalar(db, "SELECT payload FROM webhook_deliveries WHERE id = :i", i=delivery_id)
    row["history"] = rows(db, "SELECT result, http_status, duration_ms, created_at FROM webhook_attempts"
                              " WHERE delivery_id = :i ORDER BY id", i=delivery_id)
    return row
