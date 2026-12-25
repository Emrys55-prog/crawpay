"""Permissions, roles and the rules that stop privilege escalation."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services.auth.db import one, rows, run, scalar

CLIENT_ADMIN = "Client Admin"
SUPER_ADMIN = "Super Admin"
# Only the built-in Client Admin role may ever hold these: custom roles cannot be given them.
RESERVED = frozenset({"organization.delete"})
# Holding any of these requires a second factor: each can move or redirect payments.
SENSITIVE = frozenset({"payments.configure", "clients.create", "clients.revoke_credentials"})
# True when the row aliased `u` is a Client Admin. A constant: nothing from a request goes into it.
IS_CLIENT_ADMIN_SQL = ("EXISTS (SELECT 1 FROM user_roles ca JOIN roles cr ON cr.id = ca.role_id"
                       " WHERE ca.user_id = u.id AND cr.is_system = 1 AND cr.name = 'Client Admin')")
# Who may sign in: platform users, members of an active organization, and Client Admins of one that is
# waiting to be erased (so they can restore it).
MAY_SIGN_IN_SQL = ("(u.organization_id IS NULL OR o.status = 'active'"
                   f" OR (o.status = 'pending_deletion' AND {IS_CLIENT_ADMIN_SQL}))")


def permissions_of(db: Session, user_id: int) -> frozenset[str]:
    """Only permissions whose scope matches the account: platform users never get organization ones."""
    return frozenset(r["name"] for r in rows(db,
        "SELECT DISTINCT p.name FROM users u JOIN user_roles ur ON ur.user_id = u.id"
        " JOIN role_permissions rp ON rp.role_id = ur.role_id JOIN permissions p ON p.id = rp.permission_id"
        " WHERE u.id = :u AND p.scope = IF(u.organization_id IS NULL, 'platform', 'organization')", u=user_id))


def is_administrator(db: Session, user_id: int) -> bool:
    """Accounts that must use a second factor."""
    return bool(scalar(db,
        "SELECT COUNT(*) FROM users u WHERE u.id = :u AND (u.organization_id IS NULL OR EXISTS ("
        " SELECT 1 FROM user_roles ur JOIN roles r ON r.id = ur.role_id"
        " WHERE ur.user_id = u.id AND r.is_system = 1 AND r.name = :n))", u=user_id, n=CLIENT_ADMIN))


def requires_mfa(db: Session, user_id: int) -> bool:
    """Administrators, and anyone who can change Daraja credentials or obtain a merchant secret."""
    return is_administrator(db, user_id) or not SENSITIVE.isdisjoint(permissions_of(db, user_id))


def client_admins(db: Session, organization_id: int) -> list[dict]:
    """Active Client Admins who have finished setup."""
    return rows(db, f"SELECT u.id, u.name, u.email FROM users u WHERE u.organization_id = :o AND u.status = 'active'"
                    f" AND u.password_hash IS NOT NULL AND {IS_CLIENT_ADMIN_SQL} ORDER BY u.id", o=organization_id)


def create_client_admin_role(db: Session, organization_id: int) -> int:
    """Phase 4 calls this when it creates an organization."""
    role_id = run(db, "INSERT INTO roles (organization_id, name, description, is_system)"
                      " VALUES (:o, :n, 'Organization administrator', 1)", o=organization_id, n=CLIENT_ADMIN).lastrowid
    run(db, "INSERT INTO role_permissions (role_id, permission_id)"
            " SELECT :r, id FROM permissions WHERE scope = 'organization'", r=role_id)
    return role_id


def role_permissions(db: Session, role_id: int) -> set[str]:
    return {r["name"] for r in rows(db,
        "SELECT p.name FROM role_permissions rp JOIN permissions p ON p.id = rp.permission_id"
        " WHERE rp.role_id = :r", r=role_id)}


def get_role(db: Session, organization_id: int, role_id: int):
    role = one(db, "SELECT id, name, description, is_system FROM roles WHERE id = :i AND organization_id = :o",
               i=role_id, o=organization_id)
    if role is None:
        raise AppError(404, "NOT_FOUND", "Role not found.")
    return role


def list_roles(db: Session, organization_id: int) -> list[dict]:
    return [{**r, "is_system": bool(r["is_system"]), "permissions": sorted(role_permissions(db, r["id"]))}
            for r in rows(db, "SELECT id, name, description, is_system FROM roles"
                              " WHERE organization_id = :o ORDER BY name", o=organization_id)]


def require_subset(wanted: set[str], held: frozenset[str]) -> None:
    if not wanted <= held:
        raise AppError(403, "ESCALATION_REFUSED", "This involves permissions you do not hold.")


def set_role_permissions(db: Session, role_id: int, names: set[str], held: frozenset[str]) -> None:
    found = rows(db, "SELECT id, name FROM permissions WHERE scope = 'organization' AND name IN :n",
                 n=names or {""})
    if {r["name"] for r in found} != names:
        raise AppError(422, "UNKNOWN_PERMISSION", "One or more permissions are not available to organizations.")
    if names & RESERVED:
        raise AppError(422, "UNKNOWN_PERMISSION", "One or more permissions are not available to custom roles.")
    require_subset(names, held)
    run(db, "DELETE FROM role_permissions WHERE role_id = :r", r=role_id)
    for row in found:
        run(db, "INSERT INTO role_permissions (role_id, permission_id) VALUES (:r, :p)", r=role_id, p=row["id"])


def editable_role(db: Session, organization_id: int, role_id: int, held: frozenset[str]):
    role = get_role(db, organization_id, role_id)
    if role["is_system"]:
        raise AppError(403, "SYSTEM_ROLE", "Built-in roles cannot be changed.")
    require_subset(role_permissions(db, role_id), held)
    return role


def keep_a_client_admin(db: Session, organization_id: int, leaving_user_id: int) -> None:
    """Call before disabling a user or removing their roles. Locks the organization until commit."""
    run(db, "SELECT id FROM organizations WHERE id = :o FOR UPDATE", o=organization_id)
    admins = {r["id"] for r in rows(db,
        "SELECT u.id FROM users u JOIN user_roles ur ON ur.user_id = u.id JOIN roles r ON r.id = ur.role_id"
        " WHERE u.organization_id = :o AND u.status = 'active' AND u.password_hash IS NOT NULL"
        " AND r.is_system = 1 AND r.name = :n FOR UPDATE", o=organization_id, n=CLIENT_ADMIN)}
    if admins == {leaving_user_id}:
        raise AppError(409, "LAST_ADMIN", "An organization must keep at least one active Client Admin.")
