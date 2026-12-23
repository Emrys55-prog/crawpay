from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.schemas import RoleIn, RoleUpdateIn
from app.api.security import Principal, client_ip, deny, require
from app.core.errors import AppError
from app.db.session import get_db
from app.services.auth import audit, rbac
from app.services.auth.db import rows, run, scalar

router = APIRouter(tags=["roles"])


def _guard(db: Session, request: Request, p: Principal, fn, *args):
    try:
        return fn(*args)
    except AppError as error:
        if error.code == "ESCALATION_REFUSED":
            raise deny(db, request, p, error) from None
        raise


def _one(db: Session, p: Principal, role_id: int) -> dict:
    role = rbac.get_role(db, p.organization_id, role_id)
    return {**role, "is_system": bool(role["is_system"]), "permissions": sorted(rbac.role_permissions(db, role_id))}


@router.get("/permissions")
def list_permissions(p: Principal = Depends(require("roles.view")), db: Session = Depends(get_db)) -> dict:
    data = rows(db, "SELECT name, description FROM permissions WHERE scope = 'organization' ORDER BY name")
    return {"success": True, "data": data}


@router.get("/roles")
def list_roles(p: Principal = Depends(require("roles.view")), db: Session = Depends(get_db)) -> dict:
    return {"success": True, "data": rbac.list_roles(db, p.organization_id)}


@router.post("/roles", status_code=201)
def create_role(body: RoleIn, request: Request, p: Principal = Depends(require("roles.create", recent=True)),
                db: Session = Depends(get_db)) -> dict:
    try:
        role_id = run(db, "INSERT INTO roles (organization_id, name, description) VALUES (:o, :n, :d)",
                      o=p.organization_id, n=body.name, d=body.description).lastrowid
    except IntegrityError:
        db.rollback()
        raise AppError(409, "ROLE_EXISTS", "A role with this name already exists.") from None
    _guard(db, request, p, rbac.set_role_permissions, db, role_id, set(body.permissions), p.permissions)
    audit.record(db, "role.created", user_id=p.user_id, organization_id=p.organization_id, resource_type="role",
                 resource_id=role_id, ip=client_ip(request))
    db.commit()
    return {"success": True, "data": _one(db, p, role_id)}


@router.patch("/roles/{role_id}")
def update_role(role_id: int, body: RoleUpdateIn, request: Request,
                p: Principal = Depends(require("roles.update", recent=True)), db: Session = Depends(get_db)) -> dict:
    _guard(db, request, p, rbac.editable_role, db, p.organization_id, role_id, p.permissions)
    try:
        if body.name is not None:
            run(db, "UPDATE roles SET name = :n WHERE id = :i", n=body.name, i=role_id)
        if body.description is not None:
            run(db, "UPDATE roles SET description = :d WHERE id = :i", d=body.description, i=role_id)
        if body.permissions is not None:
            _guard(db, request, p, rbac.set_role_permissions, db, role_id, set(body.permissions), p.permissions)
    except IntegrityError:
        db.rollback()
        raise AppError(409, "ROLE_EXISTS", "A role with this name already exists.") from None
    audit.record(db, "role.updated", user_id=p.user_id, organization_id=p.organization_id, resource_type="role",
                 resource_id=role_id, ip=client_ip(request))
    db.commit()
    return {"success": True, "data": _one(db, p, role_id)}


@router.delete("/roles/{role_id}")
def delete_role(role_id: int, request: Request, p: Principal = Depends(require("roles.delete", recent=True)),
                db: Session = Depends(get_db)) -> dict:
    _guard(db, request, p, rbac.editable_role, db, p.organization_id, role_id, p.permissions)
    if scalar(db, "SELECT COUNT(*) FROM user_roles WHERE role_id = :r", r=role_id):
        raise AppError(409, "ROLE_IN_USE", "Remove this role from its users first.")
    run(db, "DELETE FROM roles WHERE id = :i", i=role_id)
    audit.record(db, "role.deleted", user_id=p.user_id, organization_id=p.organization_id, resource_type="role",
                 resource_id=role_id, ip=client_ip(request))
    db.commit()
    return {"success": True, "data": {}}
