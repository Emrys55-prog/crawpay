"""Turns what Safaricom says into a transaction status and reason.

Rules: a success is recorded only when STK Query says so; a status only moves away from PENDING, except that a
confirmed success may replace a NO_RESPONSE timeout; decisions use the result code, never its text.
"""
from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.services.auth.db import one, run
from app.services.webhooks import events

FINAL = {
    1: ("FAILED", "INSUFFICIENT_FUNDS"),
    1032: ("CANCELLED", "CANCELLED_BY_CUSTOMER"),
    2001: ("FAILED", "WRONG_PIN"),
    1019: ("TIMEOUT", "EXPIRED"),
}
NOT_FINAL = {1001: "CUSTOMER_BUSY", 1025: "PROMPT_ERROR", 9999: "PROMPT_ERROR", 1037: "NO_RESPONSE"}
NO_RESPONSE_AFTER = 600          # 1037 becomes TIMEOUT once the push is this old
GIVE_UP_AFTER = 24 * 3600
_STEPS = (60, 120, 300, 600)     # ages, in seconds, at which to ask; hourly after that
_CONFIRM_STEPS = (30, 60, 120, 300)


def next_delay(age: int) -> int | None:
    """Seconds until the next query for a push that is `age` seconds old; None when it is time to stop."""
    if age >= GIVE_UP_AFTER:
        return None
    for step in _STEPS:
        if age < step:
            return step - age
    return min(3600 - age % 3600, GIVE_UP_AFTER - age)


def lock(db: Session, request_id: int) -> dict:
    """Locks the request and then its transaction: the same order as stk._save, so they cannot deadlock."""
    request = one(db, "SELECT id, organization_id, environment, amount, status, checkout_request_id,"
                      " callback_receipt, callback_paid_at, callback_success,"
                      " TIMESTAMPDIFF(SECOND, created_at, NOW()) AS age FROM stk_requests WHERE id = :i FOR UPDATE",
                  i=request_id)
    txn = one(db, "SELECT status AS tx_status, outcome_reason, receipt_number FROM transactions"
                  " WHERE stk_request_id = :i FOR UPDATE", i=request_id)
    return {**request, **txn}


def open_to_change(row: dict) -> bool:
    return row["tx_status"] == "PENDING" or (row["tx_status"] == "TIMEOUT" and row["outcome_reason"] == "NO_RESPONSE")


def schedule(db: Session, request_id: int, delay: int | None) -> None:
    if delay is None:
        run(db, "UPDATE stk_requests SET next_query_at = NULL WHERE id = :i", i=request_id)
    else:
        run(db, "UPDATE stk_requests SET next_query_at = NOW() + INTERVAL :s SECOND WHERE id = :i",
            s=int(delay), i=request_id)


def _set(db: Session, request_id: int, status: str, reason: str, code: int | None, text: str | None) -> None:
    run(db, "UPDATE transactions SET status = :s, outcome_reason = :r, result_code = COALESCE(:c, result_code),"
            " result_description = COALESCE(:d, result_description) WHERE stk_request_id = :i",
        s=status, r=reason, c=code, d=(text or "")[:255] or None, i=request_id)
    events.enqueue(db, request_id)


def apply_failure(db: Session, row: dict, code: int, text: str | None) -> None:
    """A non-zero result from a callback or a query, on a row that is still open."""
    request_id = row["id"]
    if code in FINAL:
        status, reason = FINAL[code]
        _set(db, request_id, status, reason, code, text)
        schedule(db, request_id, None)
        return
    reason = NOT_FINAL.get(code, "UNRECOGNISED_CODE")
    if code == 1037 and row["age"] >= NO_RESPONSE_AFTER:
        _set(db, request_id, "TIMEOUT", reason, code, text)
    else:
        # A row already timed out for NO_RESPONSE stays so: only a final answer moves it.
        if row["tx_status"] == "PENDING":
            _set(db, request_id, "PENDING", reason, code, text)
    schedule(db, request_id, next_delay(row["age"]))


def apply_success(db: Session, row: dict, text: str | None) -> bool:
    """Only for a success that STK Query reported. False if it could not be recorded."""
    try:
        with db.begin_nested():
            run(db, "UPDATE transactions SET status = 'SUCCESS', outcome_reason = 'PAID', result_code = 0,"
                    " result_description = :d, receipt_number = :n, transaction_date = :t, confirmed_at = NOW()"
                    " WHERE stk_request_id = :i",
                d=(text or "")[:255] or None, n=row["callback_receipt"], t=row["callback_paid_at"], i=row["id"])
    except IntegrityError:  # this receipt already belongs to another payment
        _set(db, row["id"], "PENDING", "RECEIPT_CONFLICT", None, None)
        schedule(db, row["id"], None)
        return False
    schedule(db, row["id"], None)
    events.enqueue(db, row["id"])
    return True


def expire(db: Session, row: dict) -> None:
    """24 hours without a final answer. Never guessed as failed."""
    if row["tx_status"] == "PENDING":
        reason = row["outcome_reason"] if row["outcome_reason"] == "AMOUNT_MISMATCH" else "UNCONFIRMED"
        run(db, "UPDATE transactions SET outcome_reason = :r WHERE stk_request_id = :i", r=reason, i=row["id"])
    schedule(db, row["id"], None)
