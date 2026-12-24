"""The platform's registry of organizations: what Super Admin may see and change. Nothing here reads an
organization's users (beyond one yes/no), roles, clients, credentials or payments."""
from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services.auth import rbac, tokens
from app.services.auth.db import one, rows, run, scalar

_SELECT = ("SELECT o.id, o.name, o.reference, o.contact_email, o.contact_phone, o.status, o.created_at, o.updated_at,"
           " EXISTS (SELECT 1 FROM users u WHERE u.organization_id = o.id AND u.password_hash IS NOT NULL)"
           " AS setup_complete FROM organizations o")


def _public(row: dict) -> dict:
    # An erased organization has no users with passwords, so setup_complete is simply False there.
    return {**row, "setup_complete": bool(row["setup_complete"])}


def get(db: Session, organization_id: int) -> dict:
    row = one(db, f"{_SELECT} WHERE o.id = :i", i=organization_id)
    if row is None:
        raise AppError(404, "NOT_FOUND", "Organization not found.")
    return _public(row)


def search(db: Session, *, status: str | None, q: str | None, page: int, per_page: int) -> tuple[list[dict], int]:
    where, params = [], {}
    if status:
        where.append("o.status = :s")
        params["s"] = status
    if q:
        where.append("o.name LIKE :q ESCAPE '!'")
        params["q"] = "%" + q.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    total = scalar(db, f"SELECT COUNT(*) FROM organizations o{clause}", **params)
    found = rows(db, f"{_SELECT}{clause} ORDER BY o.name, o.id LIMIT :n OFFSET :k",
                 n=per_page, k=(page - 1) * per_page, **params)
    return [_public(r) for r in found], total


def _name_taken() -> AppError:
    return AppError(409, "NAME_UNAVAILABLE", "An organization with that name already exists.")


def _email_taken() -> AppError:
    return AppError(409, "EMAIL_UNAVAILABLE", "That email address cannot be used.")


def create(db: Session, data: dict, actor: int) -> tuple[int, str]:
    """Organization, Client Admin role, first user and setup link, all in the caller's transaction."""
    try:
        org = run(db, "INSERT INTO organizations (name, reference, contact_email, contact_phone)"
                      " VALUES (:n, :r, :e, :p)", n=data["name"], r=data["reference"],
                  e=data["contact_email"].lower(), p=data["contact_phone"]).lastrowid
    except IntegrityError:
        db.rollback()
        raise _name_taken() from None
    role = rbac.create_client_admin_role(db, org)
    try:
        user = run(db, "INSERT INTO users (organization_id, name, email) VALUES (:o, :n, :e)",
                   o=org, n=data["admin_name"], e=data["admin_email"].lower()).lastrowid
    except IntegrityError:
        db.rollback()
        raise _email_taken() from None
    run(db, "INSERT INTO user_roles (user_id, role_id, scope_key) VALUES (:u, :r, :o)", u=user, r=role, o=org)
    return org, tokens.issue(db, user, "setup", actor)


def lock(db: Session, organization_id: int) -> dict:
    row = one(db, "SELECT id, name, status FROM organizations WHERE id = :i FOR UPDATE", i=organization_id)
    if row is None:
        raise AppError(404, "NOT_FOUND", "Organization not found.")
    return row


def update(db: Session, organization_id: int, changes: dict) -> list[str]:
    """`changes` holds only the fields the caller sent. Column names come from this fixed list."""
    if lock(db, organization_id)["status"] == "erased":
        raise AppError(409, "ORGANIZATION_ERASED", "This organization has been erased.")
    for required in ("name", "contact_email"):
        if required in changes and changes[required] is None:
            raise AppError(422, "VALIDATION_ERROR", f"{required} cannot be empty.")
    fields = [f for f in ("name", "reference", "contact_email", "contact_phone") if f in changes]
    if not fields:
        return []
    if changes.get("contact_email"):
        changes["contact_email"] = changes["contact_email"].lower()
    try:
        run(db, f"UPDATE organizations SET {', '.join(f'{f} = :{f}' for f in fields)} WHERE id = :i",
            i=organization_id, **{f: changes[f] for f in fields})
    except IntegrityError:
        db.rollback()
        raise _name_taken() from None
    return fields


def suspend(db: Session, organization_id: int) -> bool:
    """True if it changed. Ends every session and unused link, so reactivation revives nothing."""
    status = lock(db, organization_id)["status"]
    if status == "suspended":
        return False
    if status != "active":
        raise AppError(409, "INVALID_STATE", "This organization is being deleted.")
    run(db, "UPDATE organizations SET status = 'suspended' WHERE id = :i", i=organization_id)
    for table in ("sessions", "user_tokens"):
        run(db, f"DELETE t FROM {table} t JOIN users u ON u.id = t.user_id WHERE u.organization_id = :o",
            o=organization_id)
    run(db, "UPDATE deletion_requests SET state = 'cancelled' WHERE organization_id = :o"
            " AND state IN ('requested', 'confirmed')", o=organization_id)
    run(db, "UPDATE recovery_requests SET state = 'cancelled' WHERE organization_id = :o"
            " AND state IN ('unconfirmed', 'pending', 'approved')", o=organization_id)
    return True


def reactivate(db: Session, organization_id: int) -> bool:
    status = lock(db, organization_id)["status"]
    if status == "active":
        return False
    if status != "suspended":
        raise AppError(409, "INVALID_STATE", "Only a suspended organization can be reactivated.")
    run(db, "UPDATE organizations SET status = 'active' WHERE id = :i", i=organization_id)
    return True


def invite_first_admin(db: Session, organization_id: int, name: str, email: str, actor: int) -> str:
    """Re-sends or corrects the first invitation. Refused for ever once anyone has set a password: otherwise
    the platform could create itself an account inside an organization."""
    if lock(db, organization_id)["status"] != "active":
        raise AppError(409, "INVALID_STATE", "The organization is not active.")
    users = rows(db, f"SELECT u.id, u.password_hash, {rbac.IS_CLIENT_ADMIN_SQL} AS is_admin FROM users u"
                     " WHERE u.organization_id = :o ORDER BY u.id FOR UPDATE", o=organization_id)
    if any(u["password_hash"] is not None for u in users):
        raise AppError(409, "SETUP_COMPLETE", "This organization manages its own users now.")
    admin = next((u for u in users if u["is_admin"]), None)
    email = email.lower()
    try:
        if admin:
            run(db, "UPDATE users SET name = :n, email = :e, status = 'active' WHERE id = :i",
                n=name, e=email, i=admin["id"])
            user = admin["id"]
        else:
            user = run(db, "INSERT INTO users (organization_id, name, email) VALUES (:o, :n, :e)",
                       o=organization_id, n=name, e=email).lastrowid
            role = one(db, "SELECT id FROM roles WHERE organization_id = :o AND is_system = 1 AND name = :n",
                       o=organization_id, n=rbac.CLIENT_ADMIN)
            run(db, "INSERT INTO user_roles (user_id, role_id, scope_key) VALUES (:u, :r, :o)",
                u=user, r=role["id"] if role else rbac.create_client_admin_role(db, organization_id), o=organization_id)
    except IntegrityError:
        db.rollback()
        raise _email_taken() from None
    return tokens.issue(db, user, "setup", actor)
