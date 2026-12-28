"""Requests for a live account. Made by the public on the live deployment, decided by Super Admin."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services.auth.db import one, rows, run, scalar
from app.services.organizations import registry

PER_IP_PER_HOUR = 5
MAX_PENDING = 500


def submit(db: Session, data: dict, ip: str) -> None:
    """Says nothing about whether the name or email is already known."""
    if scalar(db, "SELECT COUNT(*) FROM live_account_requests WHERE source_ip = :ip"
                  " AND created_at > NOW() - INTERVAL 1 HOUR", ip=ip) >= PER_IP_PER_HOUR:
        raise AppError(429, "RATE_LIMITED", "Too many requests. Try again later.", headers={"Retry-After": "3600"})
    email = data["admin_email"].lower()
    if scalar(db, "SELECT COUNT(*) FROM live_account_requests WHERE admin_email = :e AND state = 'pending'", e=email):
        return
    if scalar(db, "SELECT COUNT(*) FROM live_account_requests WHERE state = 'pending'") >= MAX_PENDING:
        raise AppError(503, "BUSY", "Requests cannot be taken right now. Contact support.")
    run(db, "INSERT INTO live_account_requests (organization_name, contact_email, contact_phone, admin_name,"
            " admin_email, source_ip) VALUES (:n, :c, :p, :a, :e, :ip)",
        n=data["organization_name"], c=data["contact_email"].lower(), p=data["contact_phone"],
        a=data["admin_name"], e=email, ip=ip)


def pending(db: Session) -> list[dict]:
    return rows(db, "SELECT id, organization_name, contact_email, contact_phone, admin_name, admin_email,"
                    " created_at FROM live_account_requests WHERE state = 'pending' ORDER BY id LIMIT 100")


def _lock(db: Session, request_id: int) -> dict:
    row = one(db, "SELECT * FROM live_account_requests WHERE id = :i FOR UPDATE", i=request_id)
    if row is None:
        raise AppError(404, "NOT_FOUND", "No such request.")
    if row["state"] != "pending":
        raise AppError(409, "INVALID_STATE", "This request was already decided.")
    return row


def approve(db: Session, request_id: int, actor: int) -> tuple[int, str, str]:
    """Returns (organization id, admin email, setup token). The caller commits."""
    row = _lock(db, request_id)
    organization, token = registry.create(db, {
        "name": row["organization_name"], "reference": None, "contact_email": row["contact_email"],
        "contact_phone": row["contact_phone"], "admin_name": row["admin_name"],
        "admin_email": row["admin_email"]}, actor)
    run(db, "UPDATE live_account_requests SET state = 'approved', organization_id = :o, decided_by = :u,"
            " decided_at = NOW() WHERE id = :i", o=organization, u=actor, i=request_id)
    return organization, row["admin_email"], token


def reject(db: Session, request_id: int, actor: int) -> str:
    """Returns the requester's email."""
    row = _lock(db, request_id)
    run(db, "UPDATE live_account_requests SET state = 'rejected', decided_by = :u, decided_at = NOW()"
            " WHERE id = :i", u=actor, i=request_id)
    return row["admin_email"]
