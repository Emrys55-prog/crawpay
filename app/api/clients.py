"""Merchant client management by an organization's own users. The organization always comes from the session."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.schemas import ClientCreateIn, ClientUpdateIn, RotateSecretIn
from app.api.security import Principal, client_ip, require, settings_of
from app.core.errors import AppError
from app.db.session import get_db
from app.services.auth import audit
from app.services.clients import registry

router = APIRouter(prefix="/clients", tags=["merchant clients"])


def _ok(data) -> dict:
    return {"success": True, "data": data}


def _record(db: Session, request: Request, p: Principal, action: str, client_id: int,
            details: dict | None = None) -> None:
    audit.record(db, action, user_id=p.user_id, organization_id=p.organization_id, resource_type="client",
                 resource_id=client_id, ip=client_ip(request), details=details)


@router.get("")
def list_clients(status: Literal["active", "disabled"] | None = None,
                 environment: Literal["sandbox", "production"] | None = None,
                 page: int = Query(1, ge=1, le=100000), per_page: int = Query(25, ge=1, le=100),
                 p: Principal = Depends(require("clients.view")), db: Session = Depends(get_db)) -> dict:
    items, total = registry.search(db, p.organization_id, status=status, environment=environment,
                                   page=page, per_page=per_page)
    return _ok({"items": items, "total": total, "page": page, "per_page": per_page})


@router.post("", status_code=201)
def create_client(body: ClientCreateIn, request: Request,
                  p: Principal = Depends(require("clients.create", recent=True)),
                  db: Session = Depends(get_db)) -> dict:
    if body.environment != settings_of(request).payment_environment:
        raise AppError(409, "WRONG_ENVIRONMENT",
                       f"This is the {settings_of(request).payment_environment} site. It creates no other clients.")
    client_id, secret = registry.create(db, p.organization_id, body.name, body.website_url, body.environment)
    _record(db, request, p, "client.created", client_id, {"environment": body.environment})
    db.commit()
    return _ok({**registry.get(db, p.organization_id, client_id), "api_secret": secret})


@router.get("/{client_id}")
def get_client(client_id: int, p: Principal = Depends(require("clients.view")),
               db: Session = Depends(get_db)) -> dict:
    return _ok(registry.get(db, p.organization_id, client_id))


@router.patch("/{client_id}")
def update_client(client_id: int, body: ClientUpdateIn, request: Request,
                  p: Principal = Depends(require("clients.update")), db: Session = Depends(get_db)) -> dict:
    fields = registry.update(db, p.organization_id, client_id, body.model_dump(exclude_unset=True))
    if fields:
        _record(db, request, p, "client.updated", client_id, {"fields": fields})
    db.commit()
    return _ok(registry.get(db, p.organization_id, client_id))


def _set_status(db: Session, request: Request, p: Principal, client_id: int, status: str, action: str) -> dict:
    if registry.set_status(db, p.organization_id, client_id, status):
        _record(db, request, p, action, client_id)
    db.commit()
    return _ok(registry.get(db, p.organization_id, client_id))


@router.post("/{client_id}/disable")
def disable_client(client_id: int, request: Request, p: Principal = Depends(require("clients.update")),
                   db: Session = Depends(get_db)) -> dict:
    return _set_status(db, request, p, client_id, "disabled", "client.disabled")


@router.post("/{client_id}/enable")
def enable_client(client_id: int, request: Request,
                  p: Principal = Depends(require("clients.update", recent=True)),
                  db: Session = Depends(get_db)) -> dict:
    return _set_status(db, request, p, client_id, "active", "client.enabled")


@router.post("/{client_id}/rotate-secret")
def rotate_secret(client_id: int, body: RotateSecretIn, request: Request,
                  p: Principal = Depends(require("clients.revoke_credentials", recent=True)),
                  db: Session = Depends(get_db)) -> dict:
    secret = registry.rotate(db, p.organization_id, client_id, body.keep_old_secret)
    _record(db, request, p, "client.secret_rotated", client_id, {"old_secret_kept": body.keep_old_secret})
    db.commit()
    return _ok({**registry.get(db, p.organization_id, client_id), "api_secret": secret})


@router.post("/{client_id}/revoke-old-secret")
def revoke_old_secret(client_id: int, request: Request,
                      p: Principal = Depends(require("clients.revoke_credentials")),
                      db: Session = Depends(get_db)) -> dict:
    if registry.revoke_old_secret(db, p.organization_id, client_id):
        _record(db, request, p, "client.old_secret_revoked", client_id)
    db.commit()
    return _ok(registry.get(db, p.organization_id, client_id))
