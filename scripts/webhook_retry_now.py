"""Sandbox development only: makes every waiting retry due now, so you need not wait hours."""
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_engine
from app.services import deployment
from app.services.auth.db import run


def main() -> None:
    settings = get_settings()
    if settings.is_production or settings.payment_environment != "sandbox":
        raise SystemExit("For sandbox development only.")
    with Session(get_engine()) as db:
        deployment.claim(db, settings)
        count = run(db, "UPDATE webhook_deliveries SET next_attempt_at = NOW() WHERE status IN ('PENDING', 'FAILED')"
                        ).rowcount
        db.commit()
    print(f"{count} delivery(ies) are due now.")


if __name__ == "__main__":
    main()
