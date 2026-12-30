"""Timed work: recovery links, and starting and finishing deletions. Safe to run as often as you like."""
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.session import get_engine
from app.services import health
from app.services.mail import Mailer
from app.services.organizations import deletion, recovery


def run_due(settings: Settings, mailer: Mailer) -> None:
    with Session(get_engine()) as db:
        mails = deletion.start_due(db)
        deletion.erase_due(db)
        recovery.release_due(db, settings, mailer)
        health.beat(db, "scheduler")
    mailer.send_all(mails)
