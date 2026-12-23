from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.schemas import RoleIdsIn, UserCreateIn, UserUpdateIn
from app.api.security import Principal, client_ip, deny, require
from app.core.errors import AppError
from app.db.session import get_db
from app.services.auth import audit, mfa, rbac, sessions, tokens
from app.services.auth.db import one, rows, run

router = APIRouter(prefix="/users", tags=["users"])


def _fmt(db: Session, u) -> dict:
    roles = rows(db, "SELECT r.id, r.name FROM user_roles ur JOIN roles r ON r.id = ur.role_id"
                     " WHERE ur.user_id = :u ORDER BY r.name", u=u["id"])
    return {"id": u["id"], "name": u["name"], "email": u["email"], "status": u["status"],
            "password_set": u["password_hash"] is not None, "roles": roles}


def _target(db: Session, p: Principal, user_id: int):
    u = one(db, "SELECT id, name, email, status, password_hash FROM users WHERE id = :i AND organization_id = :o",
            i=user_id, o=p.organization_id)
    if u is None:
        raise AppError(404, "NOT_FOUND", "User not found.")
    return u


def _outranked(db: Session, request: Request, p: Principal, user_id: int) -> None:
    """You may not act on someone who holds permissions you lack, or (for roles/resets) on yourself."""
    if not rbac.permissions_of(db, user_id) <= p.permissions:
        raise deny(db, request, p, AppError(403, "ESCALATION_REFUSED", "This account holds permissions you do not hold."))


def _not_self(request: Request, db: Session, p: Principal, user_id: int) -> None:
    if user_id == p.user_id:
        raise deny(db, request, p, AppError(403, "SELF_CHANGE_REFUSED", "You cannot do this to your own account."))


def _check_roles(db: Session, request: Request, p: Principal, role_ids: list[int]) -> None:
    for role_id in set(role_ids):
        rbac.get_role(db, p.organization_id, role_id)
        if not rbac.role_permissions(db, role_id) <= p.permissions:
            raise deny(db, request, p, AppError(403, "ESCALATION_REFUSED", "This role holds permissions you do not hold."))


def _assign(db: Session, p: Principal, user_id: int, role_ids: list[int]) -> None:
    run(db, "DELETE FROM user_roles WHERE user_id = :u", u=user_id)
    for role_id in set(role_ids):
        run(db, "INSERT INTO user_roles (user_id, role_id, scope_key) VALUES (:u, :r, :o)",
            u=user_id, r=role_id, o=p.organization_id)


@router.get("")
def list_users(p: Principal = Depends(require("users.view")), db: Session = Depends(get_db)) -> dict:
    data = rows(db, "SELECT id, name, email, status, password_hash FROM users WHERE organization_id = :o ORDER BY name",
                o=p.organization_id)
    return {"success": True, "data": [_fmt(db, u) for u in data]}


@router.post("", status_code=201)
def create_user(body: UserCreateIn, request: Request, p: Principal = Depends(require("users.create")),
                db: Session = Depends(get_db)) -> dict:
    if body.role_ids and "roles.assign" not in p.permissions:
        raise deny(db, request, p, AppError(403, "FORBIDDEN", "You do not have permission to do this."))
    _check_roles(db, request, p, body.role_ids)
    try:
        user_id = run(db, "INSERT INTO users (organization_id, name, email) VALUES (:o, :n, :e)",
                      o=p.organization_id, n=body.name, e=str(body.email).lower()).lastrowid
    except IntegrityError:
        db.rollback()
        raise AppError(409, "EMAIL_UNAVAILABLE", "That email address cannot be used.") from None
    _assign(db, p, user_id, body.role_ids)
    token = tokens.issue(db, user_id, "setup", p.user_id)
    audit.record(db, "user.created", user_id=p.user_id, organization_id=p.organization_id,
                 resource_type="user", resource_id=user_id, ip=client_ip(request))
    db.commit()
    return {"success": True, "data": {"id": user_id, "setup_token": token}}


@router.patch("/{user_id}")
def update_user(user_id: int, body: UserUpdateIn, request: Request, p: Principal = Depends(require("users.update")),
                db: Session = Depends(get_db)) -> dict:
    u = _target(db, p, user_id)
    if body.status is not None:
        if "users.disable" not in p.permissions:
            raise deny(db, request, p, AppError(403, "FORBIDDEN", "You do not have permission to do this."))
        if p.confirmed_age is None or p.confirmed_age > 600:
            raise AppError(403, "PASSWORD_CONFIRMATION_REQUIRED", "Confirm your password to continue.")
        _not_self(request, db, p, user_id)
    if user_id != p.user_id:
        _outranked(db, request, p, user_id)
    if body.status == "disabled" and u["status"] == "active":
        rbac.keep_a_client_admin(db, p.organization_id, user_id)
        sessions.revoke_user(db, user_id)
    if body.name is not None:
        run(db, "UPDATE users SET name = :n WHERE id = :i", n=body.name, i=user_id)
    if body.status is not None:
        run(db, "UPDATE users SET status = :s WHERE id = :i", s=body.status, i=user_id)
    audit.record(db, "user.updated", user_id=p.user_id, organization_id=p.organization_id, resource_type="user",
                 resource_id=user_id, ip=client_ip(request), details={"status": body.status, "name": body.name is not None})
    db.commit()
    return {"success": True, "data": _fmt(db, _target(db, p, user_id))}


@router.put("/{user_id}/roles")
def set_roles(user_id: int, body: RoleIdsIn, request: Request,
              p: Principal = Depends(require("roles.assign", recent=True)), db: Session = Depends(get_db)) -> dict:
    _target(db, p, user_id)
    _not_self(request, db, p, user_id)
    _outranked(db, request, p, user_id)
    _check_roles(db, request, p, body.role_ids)
    was_admin = rbac.is_administrator(db, user_id)
    if was_admin:
        keep = {r["id"] for r in rows(db, "SELECT id FROM roles WHERE organization_id = :o AND is_system = 1 AND name = :n",
                                      o=p.organization_id, n=rbac.CLIENT_ADMIN)}
        if not keep & set(body.role_ids):
            rbac.keep_a_client_admin(db, p.organization_id, user_id)
    _assign(db, p, user_id, body.role_ids)
    audit.record(db, "user.roles_set", user_id=p.user_id, organization_id=p.organization_id, resource_type="user",
                 resource_id=user_id, ip=client_ip(request), details={"role_ids": sorted(set(body.role_ids))})
    db.commit()
    return {"success": True, "data": _fmt(db, _target(db, p, user_id))}


@router.post("/{user_id}/setup-link")
def new_link(user_id: int, request: Request, p: Principal = Depends(require("users.update", recent=True)),
             db: Session = Depends(get_db)) -> dict:
    u = _target(db, p, user_id)
    _not_self(request, db, p, user_id)
    _outranked(db, request, p, user_id)
    token = tokens.issue(db, user_id, "setup" if u["password_hash"] is None else "reset", p.user_id)
    audit.record(db, "user.link_issued", user_id=p.user_id, organization_id=p.organization_id,
                 resource_type="user", resource_id=user_id, ip=client_ip(request))
    db.commit()
    return {"success": True, "data": {"setup_token": token}}


@router.post("/{user_id}/reset-mfa")
def reset_mfa(user_id: int, request: Request, p: Principal = Depends(require("users.update", recent=True)),
              db: Session = Depends(get_db)) -> dict:
    _target(db, p, user_id)
    _not_self(request, db, p, user_id)
    _outranked(db, request, p, user_id)
    mfa.remove(db, user_id)
    sessions.revoke_user(db, user_id)
    audit.record(db, "user.mfa_reset", user_id=p.user_id, organization_id=p.organization_id, resource_type="user",
                 resource_id=user_id, ip=client_ip(request))
    db.commit()
    return {"success": True, "data": {}}
