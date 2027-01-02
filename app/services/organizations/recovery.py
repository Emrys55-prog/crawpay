"""Recovery of a locked-out Client Admin.

The organization starts it (request + email confirmation), the platform approves it after receiving a
written request, and the reset link goes to the admin's own address 24 hours later. Any Client Admin can
cancel until then.
"""
from __future__ import annotations

import secrets

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError
from app.db.session import get_engine
from app.services.auth import audit, rbac, tokens
from app.services.auth.db import one, rows, run
from app.services.auth.sessions import digest
from app.services.mail import Mail, Mailer, link
from app.services.organizations.notices import to_admins

OPEN = "('unconfirmed', 'pending', 'approved')"
WAIT_HOURS = 24


def _eligible(db: Session, *, email: str | None = None, user_id: int | None = None):
    column, value = ("u.email", email) if email is not None else ("u.id", user_id)
    return one(db, f"SELECT u.id, u.email, u.organization_id FROM users u JOIN organizations o ON o.id = u.organization_id"
                   f" WHERE {column} = :v AND u.status = 'active' AND u.password_hash IS NOT NULL"
                   f" AND o.status IN ('active', 'pending_deletion') AND {rbac.IS_CLIENT_ADMIN_SQL}", v=value)


def start(settings: Settings, mailer: Mailer, email: str, ip: str) -> None:
    """Runs after the response has been sent, so timing says nothing about whether the account exists."""
    with Session(get_engine()) as db:
        user = _eligible(db, email=email)
        if user is None:
            return
        run(db, "SELECT id FROM users WHERE id = :u FOR UPDATE", u=user["id"])
        live = one(db, "SELECT id FROM recovery_requests WHERE user_id = :u AND state IN ('pending', 'approved')"
                       " AND expires_at > NOW() FOR UPDATE", u=user["id"])
        if live:
            return
        run(db, "UPDATE recovery_requests SET state = 'cancelled' WHERE user_id = :u AND state = 'unconfirmed'",
            u=user["id"])
        token = secrets.token_urlsafe(32)
        run(db, "INSERT INTO recovery_requests (organization_id, user_id, token_hash, expires_at)"
                " VALUES (:o, :u, :h, NOW() + INTERVAL 1 HOUR)",
            o=user["organization_id"], u=user["id"], h=digest(token))
        audit.record(db, "recovery.started", user_id=user["id"], organization_id=user["organization_id"], ip=ip)
        db.commit()
    mailer.send(Mail(user["email"], "Confirm your account recovery request",
                     "Someone asked to recover your account. If it was you, confirm within one hour:\n\n"
                     f"{link(settings, 'recovery', token)}\n\nIf it was not you, ignore this email."))


def confirm(db: Session, settings: Settings, token: str, ip: str) -> list[Mail]:
    row = one(db, "SELECT r.id, r.user_id, r.organization_id, u.email FROM recovery_requests r"
                  " JOIN users u ON u.id = r.user_id"
                  " WHERE r.token_hash = :h AND r.state = 'unconfirmed' AND r.expires_at > NOW() FOR UPDATE",
              h=digest(token))
    if row is None or _eligible(db, user_id=row["user_id"]) is None:
        raise tokens.invalid()
    run(db, "UPDATE recovery_requests SET state = 'pending', expires_at = NOW() + INTERVAL 72 HOUR WHERE id = :i",
        i=row["id"])
    audit.record(db, "recovery.requested", user_id=row["user_id"], organization_id=row["organization_id"], ip=ip)
    mails = to_admins(db, row["organization_id"], "Account recovery requested",
                      f"Recovery was requested for {row['email']}.\n\n"
                      "Another administrator can reset this account directly, or cancel the request after signing in.\n"
                      f"If no administrator can help, send a written request to {settings.support_email or 'platform support'}.\n"
                      "The request expires in 72 hours.")
    if settings.support_email:
        mails.append(Mail(settings.support_email, "A recovery request is waiting",
                          f"Organization {row['organization_id']}, recovery request {row['id']}. "
                          "Approve only after you receive the organization's written request."))
    return mails


def pending(db: Session) -> list[dict]:
    """What the platform may see: the organization, a masked address and dates."""
    found = rows(db, "SELECT r.id, r.organization_id, o.name AS organization, u.email, r.state, r.created_at, r.expires_at"
                     " FROM recovery_requests r JOIN organizations o ON o.id = r.organization_id"
                     " JOIN users u ON u.id = r.user_id"
                     " WHERE r.state = 'pending' AND r.expires_at > NOW() ORDER BY r.id")
    for item in found:
        local, _, domain = item["email"].partition("@")
        item["email"] = f"{local[:1]}***@{domain}"
    return found


def approve(db: Session, request_id: int, actor: int, reference: str, ip: str) -> list[Mail]:
    row = one(db, "SELECT id, organization_id, user_id FROM recovery_requests"
                  " WHERE id = :i AND state = 'pending' AND expires_at > NOW() FOR UPDATE", i=request_id)
    if row is None or _eligible(db, user_id=row["user_id"]) is None:
        raise AppError(404, "NOT_FOUND", "No recovery request is waiting for approval.")
    run(db, f"UPDATE recovery_requests SET state = 'approved', approved_by = :a, written_reference = :w,"
            f" release_at = NOW() + INTERVAL {WAIT_HOURS} HOUR, expires_at = NOW() + INTERVAL 7 DAY WHERE id = :i",
        a=actor, w=reference, i=request_id)
    audit.record(db, "recovery.approved", user_id=actor, organization_id=row["organization_id"],
                 resource_type="recovery_request", resource_id=request_id, ip=ip, details={"reference": reference})
    return to_admins(db, row["organization_id"], "Account recovery approved",
                     f"An account recovery was approved. The reset link is sent in {WAIT_HOURS} hours.\n"
                     "If this is wrong, sign in and cancel it now.")


def open_for_organization(db: Session, organization_id: int) -> list[dict]:
    return rows(db, "SELECT r.id, u.email, r.state, r.created_at, r.release_at FROM recovery_requests r"
                    " JOIN users u ON u.id = r.user_id WHERE r.organization_id = :o"
                    " AND r.state IN ('pending', 'approved') AND r.expires_at > NOW() ORDER BY r.id", o=organization_id)


def _cancelled_mail(settings: Settings, organization_id: int, request_id: int) -> list[Mail]:
    """Tells the platform that a request it was told about is gone."""
    if not settings.support_email:
        return []
    return [Mail(settings.support_email, "A recovery request was cancelled",
                 f"Organization {organization_id}, recovery request {request_id} was cancelled. "
                 "There is nothing to approve.")]


def cancel(db: Session, settings: Settings, organization_id: int, request_id: int, actor: int,
           ip: str) -> list[Mail]:
    row = one(db, f"SELECT state FROM recovery_requests WHERE id = :i AND organization_id = :o"
                  f" AND state IN {OPEN} FOR UPDATE", i=request_id, o=organization_id)
    if row is None:
        raise AppError(404, "NOT_FOUND", "Recovery request not found.")
    run(db, "UPDATE recovery_requests SET state = 'cancelled' WHERE id = :i", i=request_id)
    audit.record(db, "recovery.cancelled", user_id=actor, organization_id=organization_id,
                 resource_type="recovery_request", resource_id=request_id, ip=ip)
    # An unconfirmed request was never reported to the platform, so there is nothing to take back.
    return [] if row["state"] == "unconfirmed" else _cancelled_mail(settings, organization_id, request_id)


def cancel_for_user(db: Session, settings: Settings, user_id: int) -> list[Mail]:
    told = rows(db, "SELECT id, organization_id FROM recovery_requests WHERE user_id = :u"
                    " AND state IN ('pending', 'approved') AND expires_at > NOW() FOR UPDATE", u=user_id)
    run(db, f"UPDATE recovery_requests SET state = 'cancelled' WHERE user_id = :u AND state IN {OPEN}", u=user_id)
    return [mail for row in told for mail in _cancelled_mail(settings, row["organization_id"], row["id"])]


def release_due(db: Session, settings: Settings, mailer: Mailer) -> int:
    """Sends the reset link for approved requests whose wait is over. A failed email is retried next time."""
    sent = 0
    due = rows(db, "SELECT id, user_id, organization_id FROM recovery_requests"
                   " WHERE state = 'approved' AND release_at <= NOW() AND expires_at > NOW()")
    db.commit()
    for item in due:
        # Claim first: a cancel or a second worker that got there earlier makes this match nothing.
        if not run(db, "UPDATE recovery_requests SET state = 'sent' WHERE id = :i AND state = 'approved'",
                   i=item["id"]).rowcount:
            db.rollback()
            continue
        user = _eligible(db, user_id=item["user_id"])
        if user is None:
            run(db, "UPDATE recovery_requests SET state = 'cancelled' WHERE id = :i", i=item["id"])
            db.commit()
            continue
        token = tokens.issue(db, user["id"], "recovery", None)
        audit.record(db, "recovery.link_sent", organization_id=item["organization_id"],
                     resource_type="recovery_request", resource_id=item["id"])
        ok = mailer.send(Mail(user["email"], "Reset your account",
                              "Use this link within 24 hours to set a new password and authenticator:\n\n"
                              f"{link(settings, 'setup', token)}"))
        if ok:
            db.commit()
            sent += 1
        else:
            db.rollback()
    return sent
