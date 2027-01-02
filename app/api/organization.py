"""An organization managing itself. The organization always comes from the session, never from the request."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.schemas import ContactsIn, CredentialsIn, DeletionRequestIn
from app.api.security import Principal, client_ip, require, require_client_admin, settings_of
from app.core.deps import get_credential_service
from app.core.errors import AppError
from app.db.session import get_db
from app.services.auth.db import rows
from app.services.auth import audit
from app.services.mpesa.credentials import OrganizationCredentialService
from app.services.organizations import deletion, recovery, registry
from app.services.security.encryption import EncryptionError

router = APIRouter(prefix="/organization", tags=["organization"])
Environment = Literal["sandbox", "production"]


def _ok(data) -> dict:
    return {"success": True, "data": data}


@router.get("/setup")
def setup_checklist(request: Request, p: Principal = Depends(require("organization.view")),
                    db: Session = Depends(get_db)) -> dict:
    """What a new organization still has to do before its first payment."""
    params = {"o": p.organization_id, "e": settings_of(request).payment_environment}
    checks = {
        "credentials": "SELECT 1 FROM organization_credentials WHERE organization_id = :o AND environment = :e AND is_active = 1",
        "client": "SELECT 1 FROM clients WHERE organization_id = :o AND environment = :e AND status = 'active'",
        "webhook": "SELECT 1 FROM merchant_webhooks w JOIN clients c ON c.id = w.client_id"
                   " WHERE c.organization_id = :o AND c.environment = :e AND w.is_active = 1",
        "first_payment": "SELECT 1 FROM transactions t JOIN clients c ON c.id = t.client_id"
                         " WHERE t.organization_id = :o AND c.environment = :e AND t.status = 'SUCCESS'"}
    done = {name: bool(rows(db, sql + " LIMIT 1", **params)) for name, sql in checks.items()}
    return {"success": True, "data": {"steps": done, "complete": all(done.values())}}


@router.get("")
def profile(p: Principal = Depends(require("organization.view")), db: Session = Depends(get_db)) -> dict:
    return _ok(registry.get(db, p.organization_id))


@router.patch("")
def update_contacts(body: ContactsIn, request: Request, p: Principal = Depends(require("organization.update")),
                    db: Session = Depends(get_db)) -> dict:
    fields = registry.update(db, p.organization_id, body.model_dump(exclude_unset=True))
    if fields:
        audit.record(db, "organization.updated", user_id=p.user_id, organization_id=p.organization_id,
                     ip=client_ip(request), details={"fields": fields})
    db.commit()
    return _ok(registry.get(db, p.organization_id))


def _masked(service: OrganizationCredentialService, organization_id: int, environment: str) -> dict:
    found = service.get_masked(organization_id, environment)
    if found is None:
        raise AppError(404, "NOT_FOUND", "No credentials are stored for this environment.")
    return found


def _this_environment(request: Request, environment: str) -> None:
    if environment != settings_of(request).payment_environment:
        raise AppError(409, "WRONG_ENVIRONMENT",
                       f"This is the {settings_of(request).payment_environment} site. It holds no other credentials.")


@router.get("/credentials/{environment}")
def get_credentials(environment: Environment, request: Request, p: Principal = Depends(require("payments.view")),
                    service: OrganizationCredentialService = Depends(get_credential_service)) -> dict:
    _this_environment(request, environment)
    return _ok(_masked(service, p.organization_id, environment))


@router.put("/credentials/{environment}")
def save_credentials(environment: Environment, body: CredentialsIn, request: Request,
                     p: Principal = Depends(require("payments.configure", recent=True)),
                     db: Session = Depends(get_db),
                     service: OrganizationCredentialService = Depends(get_credential_service)) -> dict:
    _this_environment(request, environment)
    try:
        service.save(p.organization_id, environment, created_by=p.user_id, **body.model_dump())
    except IntegrityError:
        db.rollback()
        raise AppError(409, "CONFLICT", "These credentials were just saved. Try again.") from None
    except EncryptionError:
        db.rollback()
        raise AppError(503, "ENCRYPTION_NOT_CONFIGURED", "Credentials cannot be stored right now.") from None
    audit.record(db, "credentials.saved", user_id=p.user_id, organization_id=p.organization_id,
                 ip=client_ip(request), details={"environment": environment})
    db.commit()
    return _ok(_masked(service, p.organization_id, environment))


@router.get("/deletion")
def deletion_status(p: Principal = Depends(require_client_admin("organization.delete")),
                    db: Session = Depends(get_db)) -> dict:
    return _ok(deletion.current(db, p.organization_id))


@router.post("/deletion", status_code=201)
def request_deletion(body: DeletionRequestIn, request: Request, tasks: BackgroundTasks,
                     p: Principal = Depends(require_client_admin("organization.delete", recent=True)),
                     db: Session = Depends(get_db)) -> dict:
    mails = deletion.request(db, settings_of(request), p.organization_id, p.user_id, client_ip(request))
    db.commit()
    tasks.add_task(request.app.state.mailer.send_all, mails)
    return _ok(deletion.current(db, p.organization_id))


@router.delete("/deletion")
def cancel_or_restore(request: Request, tasks: BackgroundTasks,
                      p: Principal = Depends(require_client_admin("organization.delete")),
                      db: Session = Depends(get_db)) -> dict:
    action, mails = deletion.cancel_or_restore(db, p.organization_id, p.user_id, client_ip(request))
    db.commit()
    tasks.add_task(request.app.state.mailer.send_all, mails)
    return _ok({"result": action.split(".")[1]})


# organization.delete: every Client Admin keeps it, also while the organization awaits erasure.
@router.get("/recovery-requests")
def recovery_requests(p: Principal = Depends(require_client_admin("organization.delete")),
                      db: Session = Depends(get_db)) -> dict:
    return _ok(recovery.open_for_organization(db, p.organization_id))


@router.post("/recovery-requests/{request_id}/cancel")
def cancel_recovery(request_id: int, request: Request, tasks: BackgroundTasks, p: Principal = Depends(require_client_admin("organization.delete")),
                    db: Session = Depends(get_db)) -> dict:
    notices = recovery.cancel(db, settings_of(request), p.organization_id, request_id, p.user_id, client_ip(request))
    db.commit()
    tasks.add_task(request.app.state.mailer.send_all, notices)
    return _ok({})
