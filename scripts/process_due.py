"""Runs the timed organization work once.   python -m scripts.process_due

Only needed when RUN_SCHEDULER=false (schedule it every minute)."""
from app.core.config import get_settings
from app.services.mail import Mailer
from app.services.organizations import worker

if __name__ == "__main__":
    settings = get_settings()
    worker.run_due(settings, Mailer(settings))
