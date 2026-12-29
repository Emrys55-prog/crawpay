"""Sandbox development only: a pretend payment, settled by the same code the workers use. Safaricom is not called.

    python -m scripts.simulate_payment ck_test_...               succeeds
    python -m scripts.simulate_payment ck_test_... --outcome failed | cancelled | late

`late` sends "no response" first and then a success, the order your site must cope with.
"""
import argparse
import secrets
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_engine
from app.services import deployment
from app.services.auth.db import one, run
from app.services.payments import results


def create(db: Session, organization_id: int, client_id: int, amount: int, age: int) -> int:
    reference = "SIM-" + secrets.token_hex(4).upper()
    request_id = run(
        db, "INSERT INTO stk_requests (organization_id, client_id, environment, merchant_reference,"
            " idempotency_key, request_hash, phone, amount, account_reference, transaction_desc, status,"
            " callback_token, created_at) VALUES (:o, :c, 'sandbox', :r, :k, :h, '254700000000', :a, 'Simulated',"
            " 'Simulated', 'ACCEPTED', :t, NOW() - INTERVAL :g SECOND)",
        o=organization_id, c=client_id, r=reference, k=secrets.token_hex(12), h=secrets.token_hex(32),
        a=amount, t=secrets.token_hex(32), g=age).lastrowid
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
        results.apply_success(db, {**row, "callback_receipt": "SIM" + secrets.token_hex(4).upper(),
                                   "callback_paid_at": datetime.now(timezone.utc).replace(tzinfo=None)},
                              "Simulated success")
    else:
        results.apply_failure(db, row, {"failed": 1, "cancelled": 1032}[outcome], f"Simulated: {outcome}")
    db.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("api_key_id", help="the client's public key ID, not its secret")
    parser.add_argument("--amount", type=int, default=10)
    parser.add_argument("--outcome", choices=["success", "failed", "cancelled", "late"], default="success")
    args = parser.parse_args()
    settings = get_settings()
    if settings.is_production or settings.payment_environment != "sandbox":
        raise SystemExit("For sandbox development only.")
    with Session(get_engine()) as db:
        deployment.claim(db, settings)
        client = one(db, "SELECT id, organization_id FROM clients WHERE api_key_id = :k AND environment = 'sandbox'",
                     k=args.api_key_id)
        if client is None:
            raise SystemExit("No sandbox client has that key ID.")
        request_id = create(db, client["organization_id"], client["id"], args.amount,
                            results.NO_RESPONSE_AFTER + 1 if args.outcome == "late" else 0)
        db.commit()
        settle(db, request_id, args.outcome)
    print(f"Simulated payment {request_id} ({args.outcome}). The webhook worker will send what follows.")


if __name__ == "__main__":
    main()
