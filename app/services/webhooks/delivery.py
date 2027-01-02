"""Sends every delivery that is due. Run by scripts/webhook_worker.py.

A row is claimed by pushing next_attempt_at into the future, so two workers never send it together, and a
worker that dies leaves it to be picked up again. Delivery is therefore at least once.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.services.auth.db import one, rows, run
from app.services.mail import Mail
from app.services.organizations import notices
from app.services.security.encryption import EncryptionError, EncryptionService, context
from app.services.webhooks import sender, signing

logger = logging.getLogger("app.webhooks")

# The waits after attempts 1 to 7: eight attempts over about 27.5 hours.
DELAYS = (5, 300, 1800, 7200, 18000, 36000, 36000)
MAX_ATTEMPTS = len(DELAYS) + 1
LEASE_SECONDS = 90  # longer than one attempt, lookup included
BATCH = 10
PER_ENDPOINT = 2  # one slow merchant cannot fill a whole batch
SECRET_FIELD = "webhook_secret"


def run_due(db: Session, settings: Settings, encryption: EncryptionService, mailer, *, lookup=None,
            transport=None) -> int:
    db.rollback()
    due = rows(db, "SELECT id FROM (SELECT id, next_attempt_at, ROW_NUMBER() OVER"
                   " (PARTITION BY webhook_id ORDER BY next_attempt_at, id) AS position FROM webhook_deliveries"
                   " WHERE status IN ('PENDING', 'FAILED') AND next_attempt_at <= NOW()) d"
                   " WHERE position <= :p ORDER BY next_attempt_at, id LIMIT :n", p=PER_ENDPOINT, n=BATCH)
    db.rollback()
    jobs = []
    for item in due:
        try:
            job = _claim(db, settings, encryption, item["id"])
        except Exception:  # one bad row must not stop the others; the lease brings it back
            logger.exception("Could not prepare delivery %s", item["id"])
            db.rollback()
            continue
        if job:
            jobs.append(job)
    if not jobs:
        return 0

    async def one_job(job: dict) -> sender.Outcome:
        if job["headers"] is None:
            return sender.Outcome("secret_unavailable")
        return await sender.send(job["url"], job["body"], job["headers"], settings, lookup=lookup,
                                 transport=transport)

    async def send_all() -> list:
        return await asyncio.gather(*(one_job(j) for j in jobs), return_exceptions=True)

    for job, outcome in zip(jobs, asyncio.run(send_all())):
        if isinstance(outcome, BaseException):
            logger.error("Delivery %s failed unexpectedly: %s", job["id"], type(outcome).__name__)
            outcome = sender.Outcome("connection_failed")
        try:
            mails = _record(db, job, outcome, encryption)
            db.commit()
        except Exception:
            logger.exception("Could not record delivery %s", job["id"])
            db.rollback()
            continue
        mailer.send_all(mails)
    return len(jobs)


def _claim(db: Session, settings: Settings, encryption: EncryptionService, delivery_id: int) -> dict | None:
    claimed = run(db, "UPDATE webhook_deliveries SET next_attempt_at = NOW() + INTERVAL :s SECOND"
                      " WHERE id = :i AND status IN ('PENDING', 'FAILED') AND next_attempt_at <= NOW()",
                  s=LEASE_SECONDS, i=delivery_id).rowcount
    db.commit()
    if not claimed:
        return None
    row = one(db, "SELECT d.id, d.organization_id, d.webhook_id, d.event_id, d.payload, w.url, w.is_active,"
                  " w.signing_secret_enc, o.status AS organization_status, c.environment,"
                  " IF(w.previous_secret_expires_at > NOW(), w.previous_secret_enc, NULL) AS previous"
                  " FROM webhook_deliveries d JOIN merchant_webhooks w ON w.id = d.webhook_id"
                  " JOIN clients c ON c.id = d.client_id JOIN organizations o ON o.id = d.organization_id"
                  " WHERE d.id = :i", i=delivery_id)
    db.rollback()
    if (not row["is_active"] or row["organization_status"] == "erased"
            or row["environment"] != settings.payment_environment):
        end(db, "id", delivery_id, "webhook_off")
        db.commit()
        return None
    ctx = context(row["organization_id"], row["environment"], SECRET_FIELD)
    try:
        keys = [encryption.decrypt(v, ctx) for v in (row["signing_secret_enc"], row["previous"]) if v]
    except EncryptionError:
        logger.error("The webhook secret of endpoint %s cannot be decrypted", row["webhook_id"])
        return {**row, "headers": None}  # recorded as a failed attempt; nothing is sent unsigned
    body = row["payload"].encode()
    event_id = row["event_id"] or f"msg_{row['id']}"
    return {**row, "body": body, "headers": signing.headers(keys, event_id, int(time.time()), body)}


def end(db: Session, column: str, value: int, why: str) -> None:
    """Gives up on waiting deliveries. `column` is a constant chosen by our own code."""
    assert column in ("id", "webhook_id", "organization_id")
    run(db, f"UPDATE webhook_deliveries SET status = 'EXHAUSTED', last_error = :w, next_attempt_at = NULL"
            f" WHERE {column} = :v AND status IN ('PENDING', 'FAILED')", w=why, v=value)


def _record(db: Session, job: dict, outcome: sender.Outcome, encryption: EncryptionService) -> list[Mail]:
    """Writes one attempt and decides what happens next. The caller commits."""
    webhook = one(db, "SELECT id, url, organization_id, client_id, is_active FROM merchant_webhooks"
                      " WHERE id = :i FOR UPDATE", i=job["webhook_id"])
    row = one(db, "SELECT status, attempts, event FROM webhook_deliveries WHERE id = :i FOR UPDATE", i=job["id"])
    if row is None or row["status"] == "DELIVERED":
        return []
    run(db, "INSERT INTO webhook_attempts (organization_id, delivery_id, result, http_status, duration_ms)"
            " VALUES (:o, :d, :r, :h, :m)", o=job["organization_id"], d=job["id"], r=outcome.result,
        h=outcome.status, m=outcome.duration_ms)
    attempts = row["attempts"] + 1
    common = {"i": job["id"], "a": attempts, "h": outcome.status}
    if outcome.result == "delivered":
        run(db, "UPDATE webhook_deliveries SET status = 'DELIVERED', attempts = :a, last_http_status = :h,"
                " last_error = NULL, last_response_enc = NULL, next_attempt_at = NULL, delivered_at = NOW() WHERE id = :i", **common)
        return []
    response_enc = None
    if outcome.response_excerpt:
        try:
            response_enc = encryption.encrypt(outcome.response_excerpt,
                context(job["organization_id"], job["environment"], "webhook_response"))
        except EncryptionError:
            logger.warning("Could not encrypt response for delivery %s", job["id"])
    error = f"HTTP {outcome.status}" if outcome.status else outcome.result
    gone = outcome.result == "gone" and webhook["url"] == job["url"]  # the address may have changed meanwhile
    final = gone or attempts >= MAX_ATTEMPTS or row["status"] == "EXHAUSTED" or not webhook["is_active"]
    delay = None if final else DELAYS[attempts - 1] * (1 + random.random() / 10)
    run(db, "UPDATE webhook_deliveries SET status = :s, attempts = :a, last_http_status = :h, last_error = :e,"
            " last_response_enc = :body, next_attempt_at = IF(:d IS NULL, NULL, NOW() + INTERVAL :d SECOND) WHERE id = :i",
        s="EXHAUSTED" if final else "FAILED", e=error, body=response_enc, d=None if delay is None else int(delay), **common)
    if gone:
        run(db, "UPDATE merchant_webhooks SET is_active = 0, disabled_reason = 'gone' WHERE id = :i",
            i=webhook["id"])
        end(db, "webhook_id", webhook["id"], "webhook_off")
    if final and webhook["is_active"] and row["event"] != "webhook.test":
        return _notify(db, webhook, error, gone)
    return []


def _notify(db: Session, webhook: dict, error: str, gone: bool) -> list[Mail]:
    """At most one email per endpoint per day. Only the host is named: a path may hold a token."""
    first = run(db, "UPDATE merchant_webhooks SET failure_notified_at = NOW() WHERE id = :i AND"
                    " (failure_notified_at IS NULL OR failure_notified_at < NOW() - INTERVAL 24 HOUR)",
                i=webhook["id"]).rowcount
    if not first:
        return []
    host = urlsplit(webhook["url"]).hostname or "your server"
    what = ("answered 410 Gone, so the webhook was turned off" if gone
            else f"could not be reached after {MAX_ATTEMPTS} attempts ({error})")
    return notices.to_admins(
        db, webhook["organization_id"], "A payment notification could not be delivered",
        f"A webhook to {host} {what}.\n\nThe payments themselves are not affected. Sign in to see the deliveries "
        "for this client and send them again. Further failures of this endpoint are not emailed for 24 hours.")
