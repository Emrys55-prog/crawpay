"""Sandbox development only: set a client's webhook or send a test without a dashboard (that is Phase 9).

    python -m scripts.webhook_setup ck_test_... http://127.0.0.1:9000/webhook    set the address
    python -m scripts.webhook_setup ck_test_... --test                            queue a test event
    python -m scripts.webhook_setup ck_test_... --rotate                          new secret
"""
import argparse

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import get_encryption_service
from app.core.errors import AppError
from app.db.session import get_engine
from app.services import deployment
from app.services.auth.db import one
from app.services.webhooks import endpoints


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("api_key_id")
    parser.add_argument("url", nargs="?")
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--rotate", action="store_true")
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
        org, cid = client["organization_id"], client["id"]
        try:
            secret = None
            if args.url:
                secret = endpoints.save(db, settings, get_encryption_service(), org, cid, args.url)
                print("Address saved." + ("" if secret else " The secret is unchanged (--rotate for a new one)."))
            if args.rotate:
                secret = endpoints.rotate(db, get_encryption_service(), org, cid, True)
            if args.test:
                print(f"Test queued as delivery {endpoints.send_test(db, org, cid)}.")
            db.commit()
        except AppError as exc:
            raise SystemExit(exc.message) from None
    if secret:
        print(f"Signing secret (shown once): {secret}")


if __name__ == "__main__":
    main()
