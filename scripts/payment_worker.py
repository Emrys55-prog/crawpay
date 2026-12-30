"""Confirms payments with Safaricom.   python -m scripts.payment_worker   (--once for a single pass)

Run one beside each deployment, with the same APP_ENV_FILE. Without it no payment is ever marked paid.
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
from app.services.mpesa.daraja import DarajaClient
from app.services.payments import callbacks, reconcile

PAUSE_SECONDS = 5


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    with Session(get_engine()) as db:
        deployment.claim(db, settings)
    encryption = get_encryption_service()
    client = DarajaClient(settings.daraja_max_concurrent)
    logging.getLogger("app.worker").info("Payment worker started for %s", settings.payment_environment)
    try:
        while True:
            try:
                with Session(get_engine()) as db:
                    callbacks.process_waiting(db)
                    reconcile.run_due(db, settings, client, encryption)
                    health.beat(db, "payment_worker")
            except Exception:
                logging.getLogger("app.worker").exception("Payment worker pass failed")
                if "--once" in sys.argv:
                    raise
            if "--once" in sys.argv:
                return
            time.sleep(PAUSE_SECONDS)
    except KeyboardInterrupt:
        pass
    finally:
        client.close()


if __name__ == "__main__":
    main()
