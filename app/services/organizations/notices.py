"""Builds the emails that go to all of an organization's Client Admins."""
from sqlalchemy.orm import Session

from app.services.auth import rbac
from app.services.mail import Mail


def to_admins(db: Session, organization_id: int, subject: str, body: str) -> list[Mail]:
    return [Mail(a["email"], subject, body) for a in rbac.client_admins(db, organization_id)]
