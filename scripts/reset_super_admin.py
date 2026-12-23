"""Recovers a Super Admin who lost the password or the authenticator.   python -m scripts.reset_super_admin

Asks for the account's email and a new password, removes the second factor and signs the account out
everywhere. A shell on the server is the only way in: there is no web route for this.
"""
from __future__ import annotations

import getpass
import sys

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_engine
from app.services.auth import audit, mfa, passwords, sessions
from app.services.auth.db import one, run


def reset(db: Session, email: str, password: str, settings) -> int:
    user = one(db, "SELECT id FROM users WHERE email = :e AND organization_id IS NULL AND status = 'active'",
               e=email.strip().lower())
    if user is None:
        raise SystemExit("No active platform user has that email.")
    passwords.check_policy(password, email)
    run(db, "UPDATE users SET password_hash = :h, password_changed_at = NOW() WHERE id = :u",
        h=passwords.password_service(settings).hash(password), u=user["id"])
    mfa.remove(db, user["id"])
    sessions.revoke_user(db, user["id"])
    audit.record(db, "super_admin.reset", user_id=user["id"], details={"via": "script"})
    db.commit()
    return user["id"]


def main() -> None:
    email = input("Super Admin email: ").strip()
    password = getpass.getpass("New password (15+ characters): ")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("The passwords do not match.")
    with Session(get_engine()) as db:
        try:
            reset(db, email, password, get_settings())
        except Exception as exc:
            sys.exit(getattr(exc, "message", None) or str(exc))
    print("Done. Log in and enrol the authenticator app again.")


if __name__ == "__main__":
    main()
