"""Sends webhooks to merchants.   python -m scripts.webhook_worker   (--once for a single pass)

Run one beside each deployment, with the same APP_ENV_FILE, next to the payment worker.
"""
import logging
import sys
import time

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import get_encryption_service
from app.core.logging_setup import configure_logging
from app.db.session import get_engine
from app.services import deployment, health
from app.services.mail import Mailer
from app.services.webhooks import delivery

PAUSE_SECONDS = 2


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    # The HTTP library logs whole URLs at INFO, and a merchant's path may hold a token.
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    with Session(get_engine()) as db:
        deployment.claim(db, settings)
    encryption, mailer = get_encryption_service(), Mailer(settings)
    logging.getLogger("app.worker").info("Webhook worker started for %s", settings.payment_environment)
    try:
        while True:
            sent = 0
            try:
                with Session(get_engine()) as db:
                    sent = delivery.run_due(db, settings, encryption, mailer)
                    health.beat(db, "webhook_worker")
            except Exception:
                logging.getLogger("app.worker").exception("Webhook worker pass failed")
                if "--once" in sys.argv:
                    raise
            if "--once" in sys.argv:
                return
            if not sent:
                time.sleep(PAUSE_SECONDS)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
