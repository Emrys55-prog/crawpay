"""Organization deletion.

requested  (Client Admin)  -> confirmed (Super Admin, after a written request)
confirmed  -- 1 hour -->      started   (organization is 'pending_deletion', restorable for 30 days)
started    -- 30 days -->     erased
A Client Admin can cancel before it starts and restore before it is erased.
Every change of state is a conditional UPDATE, so two actors cannot both win.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError
from app.services.auth import audit
from app.services.auth.db import one, rows, run
from app.services.mail import Mail
from app.services.organizations.notices import to_admins
from app.services.webhooks import delivery

REQUEST_DAYS, WAIT_HOURS, RESTORE_DAYS = 14, 1, 30


def _lock_organization(db: Session, organization_id: int):
    return one(db, "SELECT id, name, status FROM organizations WHERE id = :o FOR UPDATE", o=organization_id)


def current(db: Session, organization_id: int):
    return one(db, "SELECT id, state, created_at, expires_at, starts_at, erase_after, message FROM deletion_requests"
                   " WHERE organization_id = :o ORDER BY id DESC LIMIT 1", o=organization_id)


def _expire(db: Session, organization_id: int) -> None:
    run(db, "UPDATE deletion_requests SET state = 'cancelled' WHERE organization_id = :o AND state = 'requested'"
            " AND expires_at <= NOW()", o=organization_id)


def request(db: Session, settings: Settings, organization_id: int, actor: int, ip: str) -> list[Mail]:
    org = _lock_organization(db, organization_id)
    _expire(db, organization_id)
    if org["status"] != "active" or one(db, "SELECT id FROM deletion_requests WHERE open_key = :o", o=organization_id):
        raise AppError(409, "DELETION_ALREADY_OPEN", "A deletion is already in progress.")
    new_id = run(db, f"INSERT INTO deletion_requests (organization_id, requested_by, expires_at)"
                     f" VALUES (:o, :u, NOW() + INTERVAL {REQUEST_DAYS} DAY)", o=organization_id, u=actor).lastrowid
    audit.record(db, "organization.deletion_requested", user_id=actor, organization_id=organization_id,
                 resource_type="deletion_request", resource_id=new_id, ip=ip)
    mails = to_admins(db, organization_id, "Deletion of your organization was requested",
                      f"Deletion was requested for {org['name']}.\n\nTo go ahead, send a written request to "
                      f"{settings.support_email or 'platform support'} within {REQUEST_DAYS} days.\n"
                      "Any administrator can cancel it after signing in.")
    if settings.support_email:
        mails.append(Mail(settings.support_email, "A deletion request is waiting",
                          f"Organization {organization_id}, deletion request {new_id}. "
                          "Confirm only after you receive the organization's written request."))
    return mails


def cancel_or_restore(db: Session, organization_id: int, actor: int, ip: str) -> tuple[str, list[Mail]]:
    org = _lock_organization(db, organization_id)
    if run(db, "UPDATE deletion_requests SET state = 'cancelled' WHERE organization_id = :o"
               " AND (state = 'requested' OR (state = 'confirmed' AND starts_at > NOW()))", o=organization_id).rowcount:
        action, subject = "organization.deletion_cancelled", "Organization deletion cancelled"
    elif run(db, "UPDATE deletion_requests SET state = 'restored' WHERE organization_id = :o"
                 " AND state = 'started' AND erase_after > NOW()", o=organization_id).rowcount:
        run(db, "UPDATE organizations SET status = 'active' WHERE id = :o AND status = 'pending_deletion'",
            o=organization_id)
        action, subject = "organization.restored", "Your organization was restored"
    else:
        raise AppError(409, "NOTHING_TO_CANCEL", "There is no deletion that can be cancelled or restored.")
    audit.record(db, action, user_id=actor, organization_id=organization_id, ip=ip)
    return action, to_admins(db, organization_id, subject, f"{subject}: {org['name']}.")


def waiting(db: Session) -> list[dict]:
    return rows(db, "SELECT d.id, d.organization_id, o.name AS organization, d.state, d.created_at, d.expires_at,"
                    " d.starts_at, d.erase_after FROM deletion_requests d JOIN organizations o ON o.id = d.organization_id"
                    " WHERE d.state IN ('confirmed', 'started') OR (d.state = 'requested' AND d.expires_at > NOW())"
                    " ORDER BY d.id")


def _waiting_request(db: Session, request_id: int):
    found = one(db, "SELECT organization_id FROM deletion_requests WHERE id = :i", i=request_id)
    if found:
        org = _lock_organization(db, found["organization_id"])
        if org["status"] == "active" and one(db, "SELECT id FROM deletion_requests WHERE id = :i"
                                                 " AND state = 'requested' AND expires_at > NOW() FOR UPDATE",
                                             i=request_id):
            return org
    raise AppError(404, "NOT_FOUND", "No deletion request is waiting for a decision.")


def confirm(db: Session, request_id: int, actor: int, reference: str, message: str, ip: str) -> list[Mail]:
    org = _waiting_request(db, request_id)
    run(db, f"UPDATE deletion_requests SET state = 'confirmed', decided_by = :a, decided_at = NOW(),"
            f" written_reference = :w, message = :m, starts_at = NOW() + INTERVAL {WAIT_HOURS} HOUR WHERE id = :i",
        a=actor, w=reference, m=message, i=request_id)
    audit.record(db, "organization.deletion_confirmed", user_id=actor, organization_id=org["id"],
                 resource_type="deletion_request", resource_id=request_id, ip=ip, details={"reference": reference})
    return to_admins(db, org["id"], "Deletion of your organization is confirmed",
                     f"{message}\n\nDeletion of {org['name']} starts in {WAIT_HOURS} hour. Any administrator can sign in "
                     f"and cancel before then. After it starts you have {RESTORE_DAYS} days to restore it.")


def reject(db: Session, request_id: int, actor: int, reason: str, ip: str) -> list[Mail]:
    org = _waiting_request(db, request_id)
    run(db, "UPDATE deletion_requests SET state = 'rejected', decided_by = :a, decided_at = NOW(), message = :m"
            " WHERE id = :i", a=actor, m=reason, i=request_id)
    audit.record(db, "organization.deletion_rejected", user_id=actor, organization_id=org["id"],
                 resource_type="deletion_request", resource_id=request_id, ip=ip)
    return to_admins(db, org["id"], "Deletion request rejected", f"The request was not accepted:\n\n{reason}")


def _end_access(db: Session, organization_id: int) -> None:
    for table in ("sessions", "user_tokens"):
        run(db, f"DELETE t FROM {table} t JOIN users u ON u.id = t.user_id WHERE u.organization_id = :o",
            o=organization_id)


def start_due(db: Session) -> list[Mail]:
    mails: list[Mail] = []
    due = rows(db, "SELECT id, organization_id FROM deletion_requests WHERE state = 'confirmed' AND starts_at <= NOW()")
    db.commit()
    for item in due:
        org_id = item["organization_id"]
        org = _lock_organization(db, org_id)
        claimed = org["status"] == "active" and run(
            db, f"UPDATE deletion_requests SET state = 'started', erase_after = NOW() + INTERVAL {RESTORE_DAYS} DAY"
                " WHERE id = :i AND state = 'confirmed'", i=item["id"]).rowcount
        if claimed:
            run(db, "UPDATE organizations SET status = 'pending_deletion' WHERE id = :o", o=org_id)
            _end_access(db, org_id)
            audit.record(db, "organization.deletion_started", organization_id=org_id)
            mails += to_admins(db, org_id, "Your organization is scheduled for erasure",
                               f"{org['name']} will be erased in {RESTORE_DAYS} days. "
                               "An administrator can sign in and restore it before then.")
        db.commit()
    return mails


def erase(db: Session, organization_id: int) -> None:
    """Removes access and secrets. Payment records, callbacks and audit logs are kept."""
    o = organization_id
    emails = [r["email"] for r in rows(db, "SELECT email FROM users WHERE organization_id = :o", o=o)]
    if emails:
        run(db, "DELETE FROM login_attempts WHERE email IN :e", e=emails)
    _end_access(db, o)
    for table in ("user_mfa", "mfa_recovery_codes"):
        run(db, f"DELETE t FROM {table} t JOIN users u ON u.id = t.user_id WHERE u.organization_id = :o", o=o)
    run(db, "DELETE FROM recovery_requests WHERE organization_id = :o", o=o)
    run(db, "DELETE FROM organization_credentials WHERE organization_id = :o", o=o)
    run(db, "DELETE FROM daraja_tokens WHERE organization_id = :o", o=o)
    run(db, "DELETE FROM live_account_requests WHERE organization_id = :o", o=o)
    run(db, "UPDATE merchant_webhooks SET is_active = 0, url = 'erased', signing_secret_enc = 'erased',"
            " previous_secret_enc = NULL, previous_secret_expires_at = NULL, disabled_reason = 'erased'"
            " WHERE organization_id = :o", o=o)
    delivery.end(db, "organization_id", o, "webhook_off")
    run(db, "UPDATE clients SET status = 'disabled', api_secret_hash = 'erased', website_url = NULL,"
        " previous_secret_hash = NULL, previous_secret_expires_at = NULL"
            " WHERE organization_id = :o", o=o)
    run(db, "UPDATE users SET name = 'Deleted user', email = CONCAT('erased-', id, '@invalid'),"
            " password_hash = NULL, status = 'disabled' WHERE organization_id = :o", o=o)
    run(db, "UPDATE organizations SET status = 'erased', contact_email = 'erased@invalid', contact_phone = NULL"
            " WHERE id = :o", o=o)


def erase_due(db: Session) -> int:
    done = 0
    due = rows(db, "SELECT id, organization_id FROM deletion_requests WHERE state = 'started' AND erase_after <= NOW()")
    db.commit()
    for item in due:
        _lock_organization(db, item["organization_id"])
        if run(db, "UPDATE deletion_requests SET state = 'erased' WHERE id = :i AND state = 'started'",
               i=item["id"]).rowcount:
            erase(db, item["organization_id"])
            audit.record(db, "organization.erased", organization_id=item["organization_id"])
            done += 1
        db.commit()
    return done
