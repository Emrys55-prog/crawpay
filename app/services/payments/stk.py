"""Starting an STK Push for a merchant and reading it back.

The organization, client and environment come only from the authenticated merchant. A push is never sent
twice: the row is committed BEFORE Safaricom is called, and nothing here retries after a send, except when
Daraja rejected the access token (in which case no prompt was sent).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
from dataclasses import dataclass
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError
from app.services.auth.db import one, run, scalar
from app.services.clients.authentication import Merchant
from app.services.mpesa import daraja, tokens
from app.services.mpesa.credentials import CredentialsNotFoundError, OrganizationCredentialService
from app.services.security.encryption import EncryptionError, EncryptionService
from app.services.webhooks import events

logger = logging.getLogger("app.payments")

PER_CLIENT_PER_MINUTE = 60
PHONE_WINDOW_SECONDS = 60
STALE_SECONDS = 120  # longer than the slowest send; after this an INITIATED row is reported as UNKNOWN
IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9._-]{8,100}")
_PHONE = re.compile(r"(?:\+?254|0)([17]\d{8})")
_BLOCKED_IN_CALLBACK = ("mpesa", "safaricom", "sql", "query", "exec")


@dataclass(frozen=True)
class PushInput:
    phone: str
    amount: int
    merchant_reference: str
    account_reference: str
    description: str

    def fingerprint(self) -> str:
        fields = [self.phone, self.amount, self.merchant_reference, self.account_reference, self.description]
        return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


def normalise_phone(value: str) -> str:
    match = _PHONE.fullmatch(value.replace(" ", ""))
    if match is None:
        raise AppError(422, "VALIDATION_ERROR", "phone must be a Kenyan mobile number, such as 0712345678.")
    return "254" + match.group(1)


def callback_base(settings: Settings) -> str:
    base = settings.mpesa_callback_base_url.strip().rstrip("/")
    parts = urlsplit(base)
    if (parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment or parts.username
            or any(word in base.lower() for word in _BLOCKED_IN_CALLBACK)):
        logger.error("MPESA_CALLBACK_BASE_URL is missing or unusable (https, without: %s)",
                     ", ".join(_BLOCKED_IN_CALLBACK))
        raise AppError(503, "PAYMENTS_NOT_CONFIGURED", "Payments are not available right now.")
    return base


# ------------------------------------------------------------------ reading
_VIEW = (
    "SELECT s.id, s.environment, s.merchant_reference, s.phone, s.amount, s.account_reference,"
    f" IF(s.status = 'INITIATED' AND s.created_at < NOW() - INTERVAL {STALE_SECONDS} SECOND, 'UNKNOWN', s.status)"
    " AS status, s.request_hash, s.checkout_request_id, s.error_message, s.created_at,"
    " t.status AS transaction_status, t.result_code, t.result_description, t.outcome_reason, t.receipt_number"
    " FROM stk_requests s LEFT JOIN transactions t ON t.stk_request_id = s.id"
)


def get(db: Session, merchant: Merchant, request_id: int) -> dict:
    row = one(db, f"{_VIEW} WHERE s.id = :i AND s.client_id = :c AND s.organization_id = :o",
              i=request_id, c=merchant.client_id, o=merchant.organization_id)
    if row is None:
        raise AppError(404, "NOT_FOUND", "No such payment request.")
    return row


def public(row: dict) -> dict:
    return {
        "id": row["id"], "status": row["status"], "transaction_status": row["transaction_status"],
        "environment": row["environment"], "merchant_reference": row["merchant_reference"],
        "account_reference": row["account_reference"], "amount": int(row["amount"]),
        "phone": row["phone"][:6] + "***" + row["phone"][-3:],
        "checkout_request_id": row["checkout_request_id"],
        "result_code": row["result_code"],
        "reason": row["result_description"] or row["error_message"],
        "outcome_reason": row["outcome_reason"], "receipt_number": row["receipt_number"],
        "created_at": row["created_at"].isoformat() + "Z",
    }


# ------------------------------------------------------------------ starting
def _replay(db: Session, merchant: Merchant, key: str, fingerprint: str) -> dict | None:
    row = one(db, f"{_VIEW} WHERE s.client_id = :c AND s.idempotency_key = :k", c=merchant.client_id, k=key)
    if row is None:
        return None
    if row["request_hash"] != fingerprint:
        raise AppError(422, "IDEMPOTENCY_KEY_REUSED", "This Idempotency-Key was used for a different request.")
    if row["status"] == "INITIATED":
        raise AppError(409, "REQUEST_IN_PROGRESS", "The first request with this key is still being sent.",
                       headers={"Retry-After": "5"})
    return row


def _check_limits(db: Session, merchant: Merchant, phone: str) -> None:
    recent = scalar(db, "SELECT COUNT(*) FROM stk_requests WHERE organization_id = :o AND client_id = :c"
                        " AND created_at > NOW() - INTERVAL 60 SECOND",
                    o=merchant.organization_id, c=merchant.client_id)
    if recent >= PER_CLIENT_PER_MINUTE:
        raise AppError(429, "RATE_LIMITED", "Too many payment requests. Slow down.", headers={"Retry-After": "60"})
    open_prompt = scalar(db, "SELECT COUNT(*) FROM stk_requests WHERE organization_id = :o AND phone = :p"
                             f" AND created_at > NOW() - INTERVAL {PHONE_WINDOW_SECONDS} SECOND"
                             " AND status <> 'FAILED'", o=merchant.organization_id, p=phone)
    if open_prompt:
        raise AppError(429, "PHONE_BUSY", "A prompt was just sent to this phone. Wait a minute.",
                       headers={"Retry-After": str(PHONE_WINDOW_SECONDS)})


def _record(db: Session, merchant: Merchant, key: str, data: PushInput, encryption: EncryptionService
            ) -> tuple[dict | None, dict, int, str]:
    """One short transaction. Returns (replayed row, credentials, new id, callback token)."""
    db.rollback()  # start clean, so that the lock below is the first statement
    # Serialises an organization's initiations, so limits and keys cannot be raced.
    status = scalar(db, "SELECT status FROM organizations WHERE id = :o FOR UPDATE", o=merchant.organization_id)
    if status != "active":
        raise AppError(403, "ORGANIZATION_INACTIVE", "This organization is not active.")
    replayed = _replay(db, merchant, key, data.fingerprint())
    if replayed:
        db.commit()
        return replayed, {}, replayed["id"], ""
    try:
        credentials = OrganizationCredentialService(db, encryption).get_for_daraja(
            merchant.organization_id, merchant.environment)
    except CredentialsNotFoundError:
        raise AppError(409, "CREDENTIALS_NOT_CONFIGURED",
                       f"This organization has no {merchant.environment} M-Pesa credentials.") from None
    except EncryptionError:
        logger.error("Stored credentials of organization %s could not be decrypted", merchant.organization_id)
        raise AppError(503, "PAYMENTS_NOT_CONFIGURED", "Payments are not available right now.") from None
    _check_limits(db, merchant, data.phone)

    token = secrets.token_hex(32)  # goes into the callback URL; only its hash is stored
    request_id = run(
        db, "INSERT INTO stk_requests (organization_id, client_id, environment, merchant_reference,"
            " idempotency_key, request_hash, phone, amount, account_reference, transaction_desc, status,"
            " callback_token, next_query_at) VALUES (:o, :c, :e, :r, :k, :h, :p, :a, :ar, :d, 'INITIATED', :t,"
            " NOW() + INTERVAL 60 SECOND)",
        o=merchant.organization_id, c=merchant.client_id, e=merchant.environment, r=data.merchant_reference,
        k=key, h=data.fingerprint(), p=data.phone, a=data.amount, ar=data.account_reference,
        d=data.description, t=hashlib.sha256(token.encode()).hexdigest()).lastrowid
    run(db, "INSERT INTO transactions (organization_id, client_id, stk_request_id, merchant_reference, phone,"
            " amount) VALUES (:o, :c, :s, :r, :p, :a)",
        o=merchant.organization_id, c=merchant.client_id, s=request_id, r=data.merchant_reference,
        p=data.phone, a=data.amount)
    db.commit()
    return None, credentials, request_id, token


def _send(client: daraja.DarajaClient, encryption: EncryptionService, merchant: Merchant, payload: dict
          ) -> daraja.Reply:
    rejected: str | None = None
    try:
        for _ in range(2):  # the second round happens only when Daraja rejected the token
            token = tokens.get_token(client, encryption, merchant.organization_id, merchant.environment,
                                     rejected=rejected)
            try:
                reply = client.stk_push(merchant.environment, token, payload)
            except Exception:  # something was possibly sent: never call that a failure
                logger.exception("Unexpected error while sending an STK Push")
                return daraja.Reply(daraja.UNKNOWN, message="No clear answer from Safaricom.")
            if reply.outcome != daraja.TOKEN_REJECTED:
                return reply
            rejected = token
    except daraja.TokenError as exc:
        return daraja.Reply(daraja.NOT_SENT, message=str(exc))
    except Exception:  # raised before anything was sent
        logger.exception("Could not prepare an STK Push")
        return daraja.Reply(daraja.NOT_SENT, message="The request could not be sent to Safaricom.")
    return daraja.Reply(daraja.REFUSED, message="Daraja rejected the access token.")


def _save(db: Session, request_id: int, reply: daraja.Reply) -> None:
    if reply.outcome == daraja.ACCEPTED:
        status, error = "ACCEPTED", None
    elif reply.outcome == daraja.UNKNOWN:
        status, error = "UNKNOWN", reply.message
    else:
        status, error = "FAILED", reply.message or "Safaricom refused the request."
    accepted = reply.outcome == daraja.ACCEPTED
    updated = run(db, "UPDATE stk_requests SET status = :s, checkout_request_id = :co, merchant_request_id = :mr,"
                      " response_code = :rc, response_description = :rd, error_message = :em"
                      " WHERE id = :i AND status = 'INITIATED'",
                  s=status, co=reply.checkout_request_id, mr=reply.merchant_request_id, rc=reply.code,
                  rd=reply.message if accepted else None, em=error, i=request_id).rowcount
    if updated and status == "FAILED":
        reason = {daraja.NOT_SENT: "NOT_SENT", daraja.BUSY: "CUSTOMER_BUSY"}.get(reply.outcome, "REFUSED")
        run(db, "UPDATE stk_requests SET next_query_at = NULL WHERE id = :i", i=request_id)
        run(db, "UPDATE transactions SET status = 'FAILED', result_description = :d, outcome_reason = :r"
                " WHERE stk_request_id = :i AND status = 'PENDING'", d=error, r=reason, i=request_id)
        events.enqueue(db, request_id)
    db.commit()
    if status != "ACCEPTED":
        logger.warning("STK request %s: %s (%s)", request_id, status, reply.code or reply.outcome)


def initiate(db: Session, settings: Settings, client: daraja.DarajaClient, encryption: EncryptionService,
             merchant: Merchant, key: str | None, data: PushInput) -> tuple[dict, bool]:
    """Returns (request row, customer_busy). Commits its own work."""
    if key is None or IDEMPOTENCY_KEY.fullmatch(key) is None:
        raise AppError(400, "IDEMPOTENCY_KEY_REQUIRED",
                       "Send an Idempotency-Key header of 8 to 100 letters, digits, '.', '_' or '-'.")
    if merchant.environment != settings.payment_environment:  # authentication refuses this first
        raise AppError(403, "WRONG_ENVIRONMENT", "This key belongs to the other environment.")
    if merchant.environment == "production" and not settings.stk_production_enabled:
        raise AppError(403, "PRODUCTION_PAYMENTS_DISABLED", "Live payments are not switched on yet.")
    base = callback_base(settings)
    # Taken before anything is written: a busy server must not leave failed payments behind.
    if not client.slots.acquire(timeout=2):
        raise AppError(503, "BUSY", "The service is busy. Retry with the same key.", headers={"Retry-After": "5"})
    try:
        replayed, credentials, request_id, token = _record(db, merchant, key, data, encryption)
        if replayed:
            return replayed, False
        secret_password, timestamp = daraja.password(credentials["shortcode"], credentials["passkey"])
        buy_goods = credentials["transaction_type"] == "CustomerBuyGoodsOnline"
        reply = _send(client, encryption, merchant, {
            "BusinessShortCode": credentials["shortcode"],
            "Password": secret_password,
            "Timestamp": timestamp,
            "TransactionType": credentials["transaction_type"],
            "Amount": data.amount,
            "PartyA": data.phone,
            "PartyB": credentials["till_number"] if buy_goods else credentials["shortcode"],
            "PhoneNumber": data.phone,
            "CallBackURL": f"{base}/api/v1/callbacks/stk/{token}",
            "AccountReference": data.account_reference,
            "TransactionDesc": data.description,
        })
        _save(db, request_id, reply)
        return get(db, merchant, request_id), reply.outcome == daraja.BUSY
    finally:
        client.slots.release()
