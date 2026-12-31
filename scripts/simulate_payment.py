"""Sandbox development only: a pretend payment, settled by the same code the workers use. Safaricom is not called.

    python -m scripts.simulate_payment ck_test_...               succeeds
    python -m scripts.simulate_payment ck_test_... --outcome failed | cancelled | late

`late` sends "no response" first and then a success, the order your site must cope with.
"""
import argparse
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_engine
from app.services import deployment
from app.services.auth.db import one
from app.services.payments import results
from app.services.payments.simulation import create, settle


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
