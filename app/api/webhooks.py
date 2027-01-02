"""Webhook settings and history for an organization's own users. There is no platform route on purpose."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.schemas import RotateSecretIn, WebhookIn
from app.api.security import Principal, client_ip, require, settings_of
from app.core.errors import AppError
from app.db.session import get_db
from app.services.auth import audit
from app.services.security.encryption import EncryptionError, EncryptionService
from app.services.webhooks import endpoints, inspector
from app.api.merchant import _encryption

router = APIRouter(prefix="/clients/{client_id}/webhook", tags=["merchant webhooks"])


def _ok(data) -> dict:
    return {"success": True, "data": data}


def _second_factor(request: Request, p: Principal) -> None:
    """These routes decide where payment data goes. A pending second factor is already refused earlier."""
    if settings_of(request).mfa_required and not p.mfa_enrolled:
        raise AppError(403, "MFA_REQUIRED", "Set up your authenticator app first.")


def _record(db: Session, request: Request, p: Principal, action: str, client_id: int) -> None:
    audit.record(db, action, user_id=p.user_id, organization_id=p.organization_id, resource_type="client",
                 resource_id=client_id, ip=client_ip(request))


@router.get("")
def get_webhook(client_id: int, p: Principal = Depends(require("clients.view")),
                db: Session = Depends(get_db)) -> dict:
    return _ok(endpoints.get(db, p.organization_id, client_id))


@router.put("")
def save_webhook(client_id: int, body: WebhookIn, request: Request,
                 p: Principal = Depends(require("clients.update", recent=True)), db: Session = Depends(get_db),
                 encryption: EncryptionService = Depends(_encryption)) -> dict:
    _second_factor(request, p)
    try:
        secret = endpoints.save(db, settings_of(request), encryption, p.organization_id, client_id, body.url)
    except EncryptionError:
        raise AppError(503, "ENCRYPTION_NOT_CONFIGURED", "The secret cannot be stored right now.") from None
    _record(db, request, p, "webhook.saved", client_id)
    db.commit()
    data = endpoints.get(db, p.organization_id, client_id)
    return _ok({**data, "signing_secret": secret} if secret else data)


@router.post("/disable")
def disable_webhook(client_id: int, request: Request, p: Principal = Depends(require("clients.update")),
                    db: Session = Depends(get_db)) -> dict:
    if endpoints.set_active(db, p.organization_id, client_id, False):
        _record(db, request, p, "webhook.disabled", client_id)
    db.commit()
    return _ok(endpoints.get(db, p.organization_id, client_id))


@router.post("/enable")
def enable_webhook(client_id: int, request: Request,
                   p: Principal = Depends(require("clients.update", recent=True)),
                   db: Session = Depends(get_db)) -> dict:
    _second_factor(request, p)
    if endpoints.set_active(db, p.organization_id, client_id, True):
        _record(db, request, p, "webhook.enabled", client_id)
    db.commit()
    return _ok(endpoints.get(db, p.organization_id, client_id))


@router.post("/rotate-secret")
def rotate_secret(client_id: int, body: RotateSecretIn, request: Request,
                  p: Principal = Depends(require("clients.update", recent=True)), db: Session = Depends(get_db),
                  encryption: EncryptionService = Depends(_encryption)) -> dict:
    _second_factor(request, p)
    secret = endpoints.rotate(db, encryption, p.organization_id, client_id, body.keep_old_secret)
    _record(db, request, p, "webhook.secret_rotated", client_id)
    db.commit()
    return _ok({**endpoints.get(db, p.organization_id, client_id), "signing_secret": secret})


@router.post("/revoke-old-secret")
def revoke_old_secret(client_id: int, request: Request, p: Principal = Depends(require("clients.update")),
                      db: Session = Depends(get_db)) -> dict:
    endpoints.revoke_old_secret(db, p.organization_id, client_id)
    _record(db, request, p, "webhook.old_secret_revoked", client_id)
    db.commit()
    return _ok(endpoints.get(db, p.organization_id, client_id))


@router.post("/test", status_code=202)
def send_test(client_id: int, request: Request, p: Principal = Depends(require("clients.update")),
              db: Session = Depends(get_db)) -> dict:
    delivery_id = endpoints.send_test(db, p.organization_id, client_id)
    _record(db, request, p, "webhook.test_sent", client_id)
    db.commit()
    return _ok({"delivery_id": delivery_id})


@router.get("/deliveries")
def deliveries(client_id: int, status: Literal["PENDING", "DELIVERED", "FAILED", "EXHAUSTED"] | None = None,
               page: int = Query(1, ge=1, le=100000), per_page: int = Query(25, ge=1, le=100),
               p: Principal = Depends(require("clients.view")), db: Session = Depends(get_db)) -> dict:
    endpoints.get(db, p.organization_id, client_id)
    items, total = endpoints.history(db, p.organization_id, client_id, status=status, page=page,
                                     per_page=per_page)
    return _ok({"items": items, "total": total, "page": page, "per_page": per_page})


@router.get("/deliveries/{delivery_id}")
def delivery_detail(client_id: int, delivery_id: int, p: Principal = Depends(require("clients.view")),
                    db: Session = Depends(get_db)) -> dict:
    return _ok(endpoints.detail(db, p.organization_id, client_id, delivery_id))


@router.get("/deliveries/{delivery_id}/inspect")
def inspect_delivery(client_id: int, delivery_id: int, p: Principal = Depends(require("clients.view")),
                     db: Session = Depends(get_db), encryption: EncryptionService = Depends(_encryption)) -> dict:
    return _ok(inspector.inspect(db, encryption, p.organization_id, client_id, delivery_id))


@router.post("/deliveries/{delivery_id}/resend", status_code=202)
def resend(client_id: int, delivery_id: int, request: Request,
           p: Principal = Depends(require("clients.update")), db: Session = Depends(get_db)) -> dict:
    endpoints.resend(db, p.organization_id, client_id, delivery_id)
    _record(db, request, p, "webhook.resent", client_id)
    db.commit()
    return _ok({"delivery_id": delivery_id})
