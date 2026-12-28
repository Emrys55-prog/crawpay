"""Safaricom's STK results. Stored first, processed second; unsigned, so never trusted for a success."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.services.auth.db import one, rows, run, scalar
from app.services.mpesa.daraja import as_code
from app.services.payments import results

logger = logging.getLogger("app.payments")

TOKEN = re.compile(r"[0-9a-f]{64}")
MAX_BODY = 16 * 1024
MAX_PER_REQUEST = 10  # a leaked URL must not be able to fill the table
_RECEIPT = re.compile(r"[A-Z0-9]{6,30}")


def store(db: Session, environment: str, token: str, body: bytes, ip: str) -> int | None:
    """Returns the new callback id, or None when there is nothing to do. Commits."""
    if TOKEN.fullmatch(token) is None or not body or len(body) > MAX_BODY:
        return None
    request = one(db, "SELECT id, organization_id FROM stk_requests WHERE callback_token = :t AND environment = :e"
                      " FOR UPDATE", t=hashlib.sha256(token.encode()).hexdigest(), e=environment)
    if request is None:
        db.rollback()
        return None
    digest = hashlib.sha256(body).hexdigest()
    seen = scalar(db, "SELECT COUNT(*) FROM callbacks WHERE stk_request_id = :s AND payload_hash = :h",
                  s=request["id"], h=digest)
    total = scalar(db, "SELECT COUNT(*) FROM callbacks WHERE stk_request_id = :s", s=request["id"])
    if seen or total >= MAX_PER_REQUEST:
        db.rollback()
        return None
    callback_id = run(db, "INSERT INTO callbacks (organization_id, stk_request_id, raw_payload, payload_hash,"
                          " source_ip) VALUES (:o, :s, :b, :h, :ip)",
                      o=request["organization_id"], s=request["id"], b=body.decode("utf-8", "replace"),
                      h=digest, ip=ip[:45]).lastrowid
    db.commit()
    return callback_id


def parse(raw: str) -> dict | None:
    try:
        data = json.loads(raw)["Body"]["stkCallback"]
        checkout, code = data["CheckoutRequestID"], as_code(data["ResultCode"])
        if not isinstance(checkout, str) or not 0 < len(checkout) <= 100 or code is None:
            return None
        items = (data.get("CallbackMetadata") or {}).get("Item") or []
        values = {i["Name"]: i.get("Value") for i in items}
        return {"checkout": checkout, "code": code, "text": str(data.get("ResultDesc", ""))[:255], "items": values}
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def _amount(value: object) -> Decimal | None:
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() else None


def _paid_at(value: object) -> datetime | None:
    try:  # Safaricom reports East Africa Time; we store UTC
        return datetime.strptime(str(value), "%Y%m%d%H%M%S") - timedelta(hours=3)
    except ValueError:
        return None


def _finish(db: Session, callback_id: int, status: str, note: str | None = None) -> None:
    run(db, "UPDATE callbacks SET processing_status = :s, last_error = :n, processed_at = NOW(),"
            " attempts = attempts + 1 WHERE id = :i", s=status, n=note, i=callback_id)


def process(db: Session, callback_id: int) -> None:
    """Safe to call twice. Commits."""
    db.rollback()
    found = one(db, "SELECT stk_request_id, raw_payload FROM callbacks WHERE id = :i", i=callback_id)
    if found is None:
        return
    row = results.lock(db, found["stk_request_id"])
    state = scalar(db, "SELECT processing_status FROM callbacks WHERE id = :i FOR UPDATE", i=callback_id)
    if state != "RECEIVED":
        db.rollback()
        return
    data = parse(found["raw_payload"])
    if data is None:
        _finish(db, callback_id, "IGNORED", "Not a readable STK result.")
        db.commit()
        return
    run(db, "UPDATE callbacks SET checkout_request_id = :c WHERE id = :i", c=data["checkout"], i=callback_id)
    if row["status"] == "FAILED" or (row["checkout_request_id"] or data["checkout"]) != data["checkout"]:
        _finish(db, callback_id, "IGNORED", "Does not match the request.")
        db.commit()
        return
    if row["checkout_request_id"] is None:  # the push reply was lost or has not been saved yet
        try:
            with db.begin_nested():
                run(db, "UPDATE stk_requests SET checkout_request_id = :c, status = 'ACCEPTED', error_message = NULL"
                        " WHERE id = :i", c=data["checkout"], i=row["id"])
        except IntegrityError:
            _finish(db, callback_id, "IGNORED", "That checkout ID belongs to another request.")
            db.commit()
            return

    if data["code"] == 0:
        _success(db, row, data, callback_id)
    elif results.open_to_change(row) and row["callback_success"]:
        # Two callbacks disagree: neither is trusted, and the queued query decides.
        _finish(db, callback_id, "IGNORED", "Conflicts with an earlier success.")
    elif results.open_to_change(row):
        results.apply_failure(db, row, data["code"], data["text"])
        _finish(db, callback_id, "PROCESSED")
    else:
        _finish(db, callback_id, "IGNORED", "Already settled.")
    db.commit()


def _success(db: Session, row: dict, data: dict, callback_id: int) -> None:
    amount = _amount(data["items"].get("Amount"))
    receipt = str(data["items"].get("MpesaReceiptNumber", ""))
    receipt = receipt if _RECEIPT.fullmatch(receipt) else None
    paid_at = _paid_at(data["items"].get("TransactionDate"))
    open_row = results.open_to_change(row)
    if not open_row and not (row["tx_status"] == "SUCCESS" and row["receipt_number"] is None):
        _finish(db, callback_id, "IGNORED", "Already settled.")
        return
    if amount != row["amount"]:
        if row["tx_status"] == "PENDING":
            run(db, "UPDATE transactions SET outcome_reason = 'AMOUNT_MISMATCH' WHERE stk_request_id = :i",
                i=row["id"])
        _finish(db, callback_id, "FAILED", "The amount differs from the request.")
        return
    if not open_row:  # confirmed earlier by a query: only the receipt was missing
        try:
            with db.begin_nested():
                run(db, "UPDATE transactions SET receipt_number = :n, transaction_date = :t"
                        " WHERE stk_request_id = :i", n=receipt, t=paid_at, i=row["id"])
        except IntegrityError:
            _finish(db, callback_id, "FAILED", "That receipt belongs to another payment.")
            return
    else:
        run(db, "UPDATE stk_requests SET callback_success = 1, callback_receipt = :n, callback_paid_at = :t"
                " WHERE id = :i", n=receipt, t=paid_at, i=row["id"])
        if row["outcome_reason"] == "AMOUNT_MISMATCH":
            run(db, "UPDATE transactions SET outcome_reason = NULL WHERE stk_request_id = :i", i=row["id"])
        results.schedule(db, row["id"], 5)  # confirm now rather than at the next step
    _finish(db, callback_id, "PROCESSED")


def process_waiting(db: Session, limit: int = 50) -> int:
    """Callbacks that were stored but not processed (a restart or an error in between)."""
    waiting = rows(db, "SELECT id FROM callbacks WHERE processing_status = 'RECEIVED' AND attempts < 5"
                       " AND received_at <= NOW() - INTERVAL 30 SECOND ORDER BY id LIMIT :n", n=limit)
    db.rollback()
    for item in waiting:
        try:
            process(db, item["id"])
        except Exception:
            logger.exception("Callback %s could not be processed", item["id"])
            db.rollback()
            run(db, "UPDATE callbacks SET attempts = attempts + 1 WHERE id = :i", i=item["id"])
            db.commit()
    return len(waiting)
