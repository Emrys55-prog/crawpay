"""Asks Safaricom what happened to every payment that is due. Run by scripts/payment_worker.py."""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.services.auth.db import one, rows, run
from app.services.mpesa import daraja, tokens
from app.services.mpesa.credentials import CredentialsNotFoundError, OrganizationCredentialService
from app.services.payments import results
from app.services.security.encryption import EncryptionError, EncryptionService
from app.services.webhooks import events

logger = logging.getLogger("app.payments")

LEASE_SECONDS = 120  # longer than one query, so two workers never ask about the same payment together
THROTTLE_SECONDS = 30


def run_due(db: Session, settings: Settings, client: daraja.DarajaClient, encryption: EncryptionService,
            limit: int = 20) -> int:
    db.rollback()
    due = rows(db, "SELECT id FROM stk_requests WHERE next_query_at <= NOW() AND environment = :e"
                   " ORDER BY next_query_at, id LIMIT :n", e=settings.payment_environment, n=limit)
    db.rollback()
    done = 0
    for item in due:
        try:
            done += _one(db, client, encryption, item["id"])
        except Exception:  # one bad row must not stop the others; the lease brings it back
            logger.exception("Could not reconcile STK request %s", item["id"])
            db.rollback()
    return done


def _one(db: Session, client: daraja.DarajaClient, encryption: EncryptionService, request_id: int) -> int:
    claimed = run(db, "UPDATE stk_requests SET next_query_at = NOW() + INTERVAL :s SECOND"
                      " WHERE id = :i AND next_query_at <= NOW()", s=LEASE_SECONDS, i=request_id).rowcount
    db.commit()
    if not claimed:
        return 0
    row = results.lock(db, request_id)
    if not results.open_to_change(row):
        results.schedule(db, request_id, None)
        db.commit()
        return 0
    db.commit()

    reply = _ask(db, client, encryption, row) if row["checkout_request_id"] else daraja.QueryReply("error")

    row = results.lock(db, request_id)  # a callback may have settled it while we waited
    if not results.open_to_change(row):
        results.schedule(db, request_id, None)
    else:
        _apply(db, row, reply)
    db.commit()
    return 1


def _ask(db: Session, client: daraja.DarajaClient, encryption: EncryptionService, row: dict) -> daraja.QueryReply:
    organization, environment = row["organization_id"], row["environment"]
    try:
        credentials = OrganizationCredentialService(db, encryption).get_for_daraja(organization, environment)
        db.rollback()
        rejected = None
        for _ in range(2):
            token = tokens.get_token(client, encryption, organization, environment, rejected=rejected)
            password, stamp = daraja.password(credentials["shortcode"], credentials["passkey"])
            reply = client.stk_query(environment, token, {
                "BusinessShortCode": credentials["shortcode"], "Password": password, "Timestamp": stamp,
                "CheckoutRequestID": row["checkout_request_id"]})
            if reply.kind != "token_rejected":
                return reply
            rejected = token
    except (CredentialsNotFoundError, EncryptionError, daraja.TokenError) as exc:
        db.rollback()
        logger.warning("STK request %s cannot be queried: %s", row["id"], type(exc).__name__)
    return daraja.QueryReply("error")


def _apply(db: Session, row: dict, reply: daraja.QueryReply) -> None:
    age = row["age"]
    last_time = age >= results.GIVE_UP_AFTER
    if reply.kind == "result":
        if reply.code == 0:
            if row["outcome_reason"] == "AMOUNT_MISMATCH" and not row["callback_success"]:
                results.schedule(db, row["id"], results.next_delay(age))  # not the amount that was asked for
            else:
                results.apply_success(db, row, reply.message)
            return
        results.apply_failure(db, row, reply.code, reply.message)
        if last_time and reply.code not in results.FINAL:
            results.expire(db, {**row, **_reason(db, row["id"])})
        return
    if last_time:
        results.expire(db, row)
        return
    # No verdict. "Still processing" keeps a NO_RESPONSE payment open; silence does not.
    if (reply.kind != "pending" and row["tx_status"] == "PENDING" and row["outcome_reason"] == "NO_RESPONSE"
            and age >= results.NO_RESPONSE_AFTER):
        run(db, "UPDATE transactions SET status = 'TIMEOUT' WHERE stk_request_id = :i", i=row["id"])
        events.enqueue(db, row["id"])
    delay = results.next_delay(age)
    if reply.kind == "throttled" or (row["callback_success"] and age < results.NO_RESPONSE_AFTER):
        delay = THROTTLE_SECONDS
    results.schedule(db, row["id"], delay)


def _reason(db: Session, request_id: int) -> dict:
    return one(db, "SELECT status AS tx_status, outcome_reason FROM transactions WHERE stk_request_id = :i",
               i=request_id)
