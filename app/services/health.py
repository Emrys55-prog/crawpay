"""Workers leave a sign of life; the platform health page reads it. Holds no organization data."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.services.auth.db import rows, run

# Seconds of silence after which a worker counts as stopped.
WORKERS = {"payment_worker": 90, "webhook_worker": 90, "scheduler": 200}


def beat(db: Session, name: str) -> None:
    run(db, "INSERT INTO worker_heartbeats (name, last_seen) VALUES (:n, NOW())"
            " ON DUPLICATE KEY UPDATE last_seen = NOW()", n=name)
    db.commit()


def workers(db: Session) -> list[dict]:
    seen = {r["name"]: r["age"] for r in rows(
        db, "SELECT name, TIMESTAMPDIFF(SECOND, last_seen, NOW()) AS age FROM worker_heartbeats")}
    return [{"name": name, "seconds_since_seen": seen.get(name),
             "running": name in seen and seen[name] <= limit} for name, limit in WORKERS.items()]
