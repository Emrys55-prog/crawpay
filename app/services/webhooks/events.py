"""Turns a settled payment into a delivery row, inside the SAME database transaction. Never commits."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.services.auth.db import one, run
from app.services.webhooks import signing

_EVENTS = {"SUCCESS": "payment.succeeded", "FAILED": "payment.failed", "CANCELLED": "payment.failed",
           "TIMEOUT": "payment.failed"}


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def body(event: str, data: dict) -> str:
    return json.dumps({"type": event, "timestamp": now(), "data": data}, separators=(",", ":"), ensure_ascii=False)


def enqueue(db: Session, request_id: int) -> None:
    """Does nothing while the payment is PENDING, when the client has no active webhook, or for a repeat."""
    row = one(db, "SELECT s.id, s.environment, s.merchant_reference, s.account_reference, s.amount, s.phone,"
                  " s.created_at, t.id AS transaction_id, t.status, t.outcome_reason, t.result_code,"
                  " t.receipt_number, w.id AS webhook_id, w.organization_id, w.client_id"
                  " FROM stk_requests s JOIN transactions t ON t.stk_request_id = s.id"
                  " JOIN merchant_webhooks w ON w.client_id = s.client_id AND w.organization_id = s.organization_id"
                  " WHERE s.id = :i AND w.is_active = 1", i=request_id)
    if row is None or row["status"] not in _EVENTS:
        return
    event = _EVENTS[row["status"]]
    payload = body(event, {
        "environment": row["environment"], "request_id": row["id"],
        "merchant_reference": row["merchant_reference"], "account_reference": row["account_reference"],
        "amount": int(row["amount"]), "phone": row["phone"][:6] + "***" + row["phone"][-3:],
        "status": row["status"], "reason": row["outcome_reason"], "result_code": row["result_code"],
        "receipt_number": row["receipt_number"], "created_at": row["created_at"].isoformat() + "Z"})
    run(db, "INSERT INTO webhook_deliveries (organization_id, client_id, webhook_id, transaction_id, event,"
            " event_id, payload, next_attempt_at) VALUES (:o, :c, :w, :t, :e, :u, :p, NOW())"
            " ON DUPLICATE KEY UPDATE transaction_id = transaction_id",
        o=row["organization_id"], c=row["client_id"], w=row["webhook_id"], t=row["transaction_id"], e=event,
        u=signing.new_event_id(), p=payload)
