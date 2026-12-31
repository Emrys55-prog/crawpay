"""Development-only sandbox payments. No request is sent to M-Pesa."""
from datetime import datetime, timezone
from hashlib import sha256
import secrets

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services.auth.db import one, run
from app.services.payments import results


def create(db: Session, organization_id: int, client_id: int, amount: int, age: int,
           key: str | None = None, request_hash: str | None = None) -> int:
    reference = "SIM-" + secrets.token_hex(4).upper()
    request_id = run(
        db, "INSERT INTO stk_requests (organization_id, client_id, environment, merchant_reference,"
            " idempotency_key, request_hash, phone, amount, account_reference, transaction_desc, status,"
            " callback_token, created_at) VALUES (:o, :c, 'sandbox', :r, :k, :h, '254700000000', :a, 'Simulated',"
            " 'Simulated', 'ACCEPTED', :t, NOW() - INTERVAL :g SECOND)",
        o=organization_id, c=client_id, r=reference, k=key or secrets.token_hex(12),
        h=request_hash or secrets.token_hex(32), a=amount, t=secrets.token_hex(32), g=age).lastrowid
    run(db, "INSERT INTO transactions (organization_id, client_id, stk_request_id, merchant_reference, phone,"
            " amount) VALUES (:o, :c, :s, :r, '254700000000', :a)",
        o=organization_id, c=client_id, s=request_id, r=reference, a=amount)
    return request_id


def settle(db: Session, request_id: int, outcome: str) -> None:
    if outcome == "late":
        results.apply_failure(db, results.lock(db, request_id), 1037, "Simulated: no response")
        db.commit()
        outcome = "success"
    row = results.lock(db, request_id)
    if outcome == "success":
        if not results.apply_success(db, {**row, "callback_receipt": "SIM" + secrets.token_hex(4).upper(),
                                          "callback_paid_at": datetime.now(timezone.utc).replace(tzinfo=None)},
                                     "Simulated success"):
            raise AppError(409, "RECEIPT_CONFLICT", "Could not record the simulated payment. Try again.")
    else:
        results.apply_failure(db, row, {"failed": 1, "cancelled": 1032}[outcome], f"Simulated: {outcome}")
    db.commit()


def successful(db: Session, organization_id: int, client_id: int, amount: int, key: str) -> tuple[int, bool]:
    """Serialize retries per client and record one sandbox payment for each key."""
    client = one(db, "SELECT id, status, environment FROM clients WHERE id = :c AND organization_id = :o FOR UPDATE",
                 c=client_id, o=organization_id)
    if not client or client["environment"] != "sandbox":
        raise AppError(404, "NOT_FOUND", "Sandbox client not found.")
    if client["status"] != "active":
        raise AppError(409, "CLIENT_DISABLED", "Enable this client first.")
    digest = sha256(str(amount).encode()).hexdigest()
    existing = one(db, "SELECT s.request_hash, t.id FROM stk_requests s JOIN transactions t ON t.stk_request_id = s.id"
                       " WHERE s.client_id = :c AND s.idempotency_key = :k", c=client_id, k=key)
    if existing:
        if existing["request_hash"] != digest:
            raise AppError(409, "IDEMPOTENCY_CONFLICT", "This request key was used for a different amount.")
        return existing["id"], False
    request_id = create(db, organization_id, client_id, amount, 0, key, digest)
    row = results.lock(db, request_id)
    if not results.apply_success(db, {**row, "callback_receipt": "SIM" + secrets.token_hex(4).upper(),
                                      "callback_paid_at": datetime.now(timezone.utc).replace(tzinfo=None)}, "Simulated success"):
        raise AppError(409, "RECEIPT_CONFLICT", "Could not record the simulated payment. Try again.")
    payment = one(db, "SELECT id FROM transactions WHERE stk_request_id = :s", s=request_id)
    return payment["id"], True
