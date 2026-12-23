"""Creates the first Super Admin.   python -m scripts.create_super_admin

Prompts for the password (never on the command line), refuses when a Super Admin already exists.
Run it once per environment, from a trusted shell on the server.
"""
from __future__ import annotations

import getpass
import re
import sys

from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.db.session import get_engine
from app.services.auth import audit, passwords
from app.services.auth.db import one, run, scalar
from sqlalchemy.orm import Session


def create(db: Session, name: str, email: str, password: str, settings) -> int:
    role = one(db, "SELECT id FROM roles WHERE organization_id IS NULL AND name = 'Super Admin'")
    if role is None:
        raise SystemExit("The Super Admin role is missing: run the database seeder first.")
    if scalar(db, "SELECT COUNT(*) FROM user_roles WHERE role_id = :r", r=role["id"]):
        raise SystemExit("A Super Admin already exists. Use scripts.reset_super_admin if you lost access.")
    email = email.strip().lower()
    passwords.check_policy(password, email, name)
    try:
        uid = run(db, "INSERT INTO users (name, email, password_hash, password_changed_at)"
                      " VALUES (:n, :e, :h, NOW())", n=name, e=email,
                  h=passwords.password_service(settings).hash(password)).lastrowid
    except IntegrityError:
        db.rollback()
        raise SystemExit("That email address is already in use.") from None
    run(db, "INSERT INTO user_roles (user_id, role_id, scope_key) VALUES (:u, :r, 0)", u=uid, r=role["id"])
    audit.record(db, "super_admin.created", user_id=uid, details={"via": "script"})
    db.commit()
    return uid


def main() -> None:
    settings = get_settings()
    name = input("Full name: ").strip()
    email = input("Email: ").strip()
    if not name or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        sys.exit("Enter a name and a valid email address.")
    password = getpass.getpass("Password (15+ characters): ")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("The passwords do not match.")
    with Session(get_engine()) as db:
        try:
            uid = create(db, name, email, password, settings)
        except Exception as exc:  # AppError from the password policy
            sys.exit(getattr(exc, "message", None) or str(exc))
    print(f"Super Admin created (user id {uid}). Log in, then set up your authenticator app.")


if __name__ == "__main__":
    main()
