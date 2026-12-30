"""Super Admin routes. Registry records and written-request approvals only."""
from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from sqlalchemy.orm import Session

from app import __version__
from app.api.schemas import (ConfirmDeletionIn, InviteIn, OrganizationCreateIn, OrganizationUpdateIn, ReasonIn,
                             WrittenRequestIn)
from app.api.security import Principal, client_ip, require_platform, settings_of
from app.db.session import get_db
from app.services.auth.db import rows, scalar
from app.services import health
from app.services.auth import audit
from app.services.mail import Mail, link
from app.services.organizations import deletion, live_requests, notices, recovery, registry

router = APIRouter(prefix="/platform", tags=["platform"])


def _ok(data) -> dict:
    return {"success": True, "data": data}


def _record(db: Session, request: Request, p: Principal, action: str, organization_id: int,
            details: dict | None = None) -> None:
    audit.record(db, action, user_id=p.user_id, organization_id=organization_id, resource_type="organization",
                 resource_id=organization_id, ip=client_ip(request), details=details)


def _invitation(request: Request, tasks: BackgroundTasks, email: str, token: str) -> dict:
    """Emails the setup link to the admin. The platform only sees the token outside production, for testing."""
    settings = settings_of(request)
    mail = Mail(email.lower(), "Set up your administrator account",
                "An administrator account was created for you. Set your password within 24 hours:\n\n"
                f"{link(settings, 'setup', token)}")
    tasks.add_task(request.app.state.mailer.send, mail)
    return {} if settings.is_production else {"setup_token": token}


@router.get("/overview")
def overview(p: Principal = Depends(require_platform("organizations.view")), db: Session = Depends(get_db)) -> dict:
    """Counts from the platform's own registry. Nothing here is built from an organization's data."""
    counts = {r["status"]: r["n"] for r in rows(db, "SELECT status, COUNT(*) AS n FROM organizations GROUP BY status")}
    return _ok({"organizations": counts, "waiting": {
        "live_requests": len(live_requests.pending(db)), "recovery": len(recovery.pending(db)),
        "deletion": len(deletion.waiting(db))}})


@router.get("/growth")
def growth(p: Principal = Depends(require_platform("organizations.view")), db: Session = Depends(get_db)) -> dict:
    """Registrations per month for a year, and how long the oldest request of each kind has waited."""
    months = rows(db, "SELECT DATE_FORMAT(created_at, '%Y-%m') AS month, COUNT(*) AS count FROM organizations"
                      " WHERE created_at >= DATE_FORMAT(NOW() - INTERVAL 11 MONTH, '%Y-%m-01')"
                      " GROUP BY month ORDER BY month")
    oldest = {}
    for name, found in (("live_requests", live_requests.pending(db)), ("recovery", recovery.pending(db)),
                        ("deletion", deletion.waiting(db))):
        first = min((r["created_at"] for r in found), default=None)
        oldest[name] = (first if isinstance(first, str) or first is None else first.isoformat() + "Z")
    return _ok({"new_per_month": months, "oldest_waiting": oldest})


@router.get("/audit-log")
def platform_audit(action: str | None = Query(None, max_length=100, pattern=r"^[a-z_.]+$"),
                   organization_id: int | None = Query(None, ge=1),
                   date_from: date | None = None, date_to: date | None = None,
                   page: int = Query(1, ge=1, le=100000), per_page: int = Query(25, ge=1, le=100),
                   p: Principal = Depends(require_platform("platform.audit_logs.view")),
                   db: Session = Depends(get_db)) -> dict:
    """Only what platform users did. What an organization's people did is not read here."""
    where, params = ["u.organization_id IS NULL"], {}
    if action:
        where.append("(a.action = :a OR a.action LIKE :l ESCAPE '!')")
        params.update(a=action, l=action.replace("_", "!_") + ".%")
    if organization_id:
        where.append("a.organization_id = :o")
        params["o"] = organization_id
    if date_from:
        where.append("a.created_at >= :f")
        params["f"] = date_from
    if date_to:
        where.append("a.created_at < :u + INTERVAL 1 DAY")
        params["u"] = date_to
    clause = " FROM audit_logs a JOIN users u ON u.id = a.user_id WHERE " + " AND ".join(where)
    total = scalar(db, "SELECT COUNT(*)" + clause, **params)
    found = rows(db, "SELECT a.id, a.action, a.organization_id, a.resource_type, a.resource_id, a.ip_address,"
                     " a.created_at, u.email AS user_email" + clause + " ORDER BY a.id DESC LIMIT :n OFFSET :k",
                 n=per_page, k=(page - 1) * per_page, **params)
    for row in found:
        row["created_at"] = row["created_at"].isoformat() + "Z"
    return _ok({"items": found, "total": total, "page": page, "per_page": per_page})


@router.get("/health")
def system_health(p: Principal = Depends(require_platform("organizations.view")),
                  db: Session = Depends(get_db)) -> dict:
    """Whether the parts are running. No payment or organization figures."""
    return _ok({"database": True, "version": __version__, "workers": health.workers(db)})


@router.get("/organizations")
def list_organizations(status: Literal["active", "suspended", "pending_deletion", "erased"] | None = None,
                       q: str | None = Query(None, max_length=150), page: int = Query(1, ge=1, le=100000),
                       per_page: int = Query(25, ge=1, le=100),
                       p: Principal = Depends(require_platform("organizations.view")),
                       db: Session = Depends(get_db)) -> dict:
    items, total = registry.search(db, status=status, q=q, page=page, per_page=per_page)
    return _ok({"items": items, "total": total, "page": page, "per_page": per_page})


@router.get("/organizations/{organization_id}")
def get_organization(organization_id: int, p: Principal = Depends(require_platform("organizations.view")),
                     db: Session = Depends(get_db)) -> dict:
    return _ok(registry.get(db, organization_id))


@router.post("/organizations", status_code=201)
def create_organization(body: OrganizationCreateIn, request: Request, tasks: BackgroundTasks,
                        p: Principal = Depends(require_platform("organizations.create", recent=True)),
                        db: Session = Depends(get_db)) -> dict:
    org, token = registry.create(db, body.model_dump(), p.user_id)
    _record(db, request, p, "organization.created", org)
    db.commit()
    return _ok({**registry.get(db, org), **_invitation(request, tasks, str(body.admin_email), token)})


@router.patch("/organizations/{organization_id}")
def update_organization(organization_id: int, body: OrganizationUpdateIn, request: Request,
                        p: Principal = Depends(require_platform("organizations.update")),
                        db: Session = Depends(get_db)) -> dict:
    fields = registry.update(db, organization_id, body.model_dump(exclude_unset=True))
    if fields:
        _record(db, request, p, "organization.updated", organization_id, {"fields": fields})
    db.commit()
    return _ok(registry.get(db, organization_id))


@router.post("/organizations/{organization_id}/suspend")
def suspend(organization_id: int, body: ReasonIn, request: Request, tasks: BackgroundTasks,
            p: Principal = Depends(require_platform("organizations.suspend", recent=True)),
            db: Session = Depends(get_db)) -> dict:
    mails = []
    if registry.suspend(db, organization_id):
        _record(db, request, p, "organization.suspended", organization_id, {"reason": body.reason})
        mails = notices.to_admins(db, organization_id, "Your organization was suspended",
                                  f"Reason given: {body.reason}")
    db.commit()
    tasks.add_task(request.app.state.mailer.send_all, mails)
    return _ok(registry.get(db, organization_id))


@router.post("/organizations/{organization_id}/reactivate")
def reactivate(organization_id: int, request: Request, tasks: BackgroundTasks,
               p: Principal = Depends(require_platform("organizations.suspend", recent=True)),
               db: Session = Depends(get_db)) -> dict:
    mails = []
    if registry.reactivate(db, organization_id):
        _record(db, request, p, "organization.reactivated", organization_id)
        mails = notices.to_admins(db, organization_id, "Your organization was reactivated", "You can sign in again.")
    db.commit()
    tasks.add_task(request.app.state.mailer.send_all, mails)
    return _ok(registry.get(db, organization_id))


@router.post("/organizations/{organization_id}/admin-invite")
def admin_invite(organization_id: int, body: InviteIn, request: Request, tasks: BackgroundTasks,
                 p: Principal = Depends(require_platform("organizations.create", recent=True)),
                 db: Session = Depends(get_db)) -> dict:
    token = registry.invite_first_admin(db, organization_id, body.name, str(body.email), p.user_id)
    _record(db, request, p, "organization.admin_invited", organization_id)
    db.commit()
    return _ok(_invitation(request, tasks, str(body.email), token))


@router.get("/recovery-requests")
def recovery_requests(p: Principal = Depends(require_platform("organizations.view")),
                      db: Session = Depends(get_db)) -> dict:
    return _ok(recovery.pending(db))


@router.post("/recovery-requests/{request_id}/approve")
def approve_recovery(request_id: int, body: WrittenRequestIn, request: Request, tasks: BackgroundTasks,
                     p: Principal = Depends(require_platform("organizations.update", recent=True)),
                     db: Session = Depends(get_db)) -> dict:
    mails = recovery.approve(db, request_id, p.user_id, body.written_reference, client_ip(request))
    db.commit()
    tasks.add_task(request.app.state.mailer.send_all, mails)
    return _ok({})


@router.get("/deletion-requests")
def deletion_requests(p: Principal = Depends(require_platform("organizations.view")),
                      db: Session = Depends(get_db)) -> dict:
    return _ok(deletion.waiting(db))


@router.post("/deletion-requests/{request_id}/confirm")
def confirm_deletion(request_id: int, body: ConfirmDeletionIn, request: Request, tasks: BackgroundTasks,
                     p: Principal = Depends(require_platform("organizations.confirm_deletion", recent=True)),
                     db: Session = Depends(get_db)) -> dict:
    mails = deletion.confirm(db, request_id, p.user_id, body.written_reference, body.message, client_ip(request))
    db.commit()
    tasks.add_task(request.app.state.mailer.send_all, mails)
    return _ok({})


@router.post("/deletion-requests/{request_id}/reject")
def reject_deletion(request_id: int, body: ReasonIn, request: Request, tasks: BackgroundTasks,
                    p: Principal = Depends(require_platform("organizations.confirm_deletion", recent=True)),
                    db: Session = Depends(get_db)) -> dict:
    mails = deletion.reject(db, request_id, p.user_id, body.reason, client_ip(request))
    db.commit()
    tasks.add_task(request.app.state.mailer.send_all, mails)
    return _ok({})


@router.get("/live-requests")
def live_account_requests(p: Principal = Depends(require_platform("organizations.view")),
                          db: Session = Depends(get_db)) -> dict:
    return _ok(live_requests.pending(db))


@router.post("/live-requests/{request_id}/approve", status_code=201)
def approve_live_request(request_id: int, request: Request, tasks: BackgroundTasks,
                         p: Principal = Depends(require_platform("organizations.create", recent=True)),
                         db: Session = Depends(get_db)) -> dict:
    org, email, token = live_requests.approve(db, request_id, p.user_id)
    _record(db, request, p, "organization.created", org, {"live_request": request_id})
    db.commit()
    return _ok({**registry.get(db, org), **_invitation(request, tasks, email, token)})


@router.post("/live-requests/{request_id}/reject")
def reject_live_request(request_id: int, body: ReasonIn, request: Request, tasks: BackgroundTasks,
                        p: Principal = Depends(require_platform("organizations.create", recent=True)),
                        db: Session = Depends(get_db)) -> dict:
    email = live_requests.reject(db, request_id, p.user_id)
    audit.record(db, "live_request.rejected", user_id=p.user_id, resource_type="live_request",
                 resource_id=request_id, ip=client_ip(request), details={"reason": body.reason})
    db.commit()
    tasks.add_task(request.app.state.mailer.send, Mail(email, "Your live account request",
                                                        f"Your request was not approved.\n\nReason: {body.reason}"))
    return _ok({})
