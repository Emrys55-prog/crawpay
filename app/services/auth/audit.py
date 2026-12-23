"""Audit trail. Never pass passwords, cookies, tokens or codes in details."""
import json

from sqlalchemy.orm import Session

from app.services.auth.db import run


def record(db: Session, action: str, *, user_id=None, organization_id=None, resource_type=None,
           resource_id=None, ip=None, details: dict | None = None) -> None:
    run(db,
        "INSERT INTO audit_logs (organization_id, user_id, action, resource_type, resource_id, details, ip_address)"
        " VALUES (:o, :u, :a, :t, :r, :d, :ip)",
        o=organization_id, u=user_id, a=action, t=resource_type,
        r=None if resource_id is None else str(resource_id),
        d=json.dumps(details) if details else None, ip=ip)
