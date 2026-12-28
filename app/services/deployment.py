"""Ties a database to one environment, so a deployment can never run on the other one's data."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.services.auth.db import run, scalar


class WrongDatabaseError(RuntimeError):
    pass


def claim(db: Session, settings: Settings) -> None:
    """Called at start by the web app and the worker. The first start records the environment."""
    wanted = settings.payment_environment
    recorded = scalar(db, "SELECT environment FROM deployment_identity WHERE id = 1")
    if recorded is None:
        other = "production" if wanted == "sandbox" else "sandbox"
        for table in ("clients", "organization_credentials", "stk_requests"):
            if scalar(db, f"SELECT COUNT(*) FROM {table} WHERE environment = :e", e=other):
                raise WrongDatabaseError(f"This database holds {other} data in {table}. "
                                         f"Use an empty database for the {wanted} deployment.")
        run(db, "INSERT IGNORE INTO deployment_identity (id, environment) VALUES (1, :e)", e=wanted)
        db.commit()
        recorded = scalar(db, "SELECT environment FROM deployment_identity WHERE id = 1")
    if recorded != wanted:
        raise WrongDatabaseError(f"This database belongs to {recorded}, but PAYMENT_ENVIRONMENT is {wanted}.")
