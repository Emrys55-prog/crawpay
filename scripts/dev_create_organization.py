"""DEVELOPMENT ONLY. Makes an organization with a Client Admin and prints a setup token, so Phase 3 can be tried
before Phase 4 exists.   python -m scripts.dev_create_organization "Acme Ltd" admin@acme.test "Ada Admin" """
import sys

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_engine
from app.services.auth import rbac, tokens
from app.services.auth.db import run

if __name__ == "__main__":
    if get_settings().is_production:
        sys.exit("Refusing to run in production.")
    org_name, email, name = sys.argv[1:4]
    with Session(get_engine()) as db:
        org = run(db, "INSERT INTO organizations (name, contact_email) VALUES (:n, :e)", n=org_name, e=email).lastrowid
        role = rbac.create_client_admin_role(db, org)
        uid = run(db, "INSERT INTO users (organization_id, name, email) VALUES (:o, :n, :e)", o=org, n=name, e=email).lastrowid
        run(db, "INSERT INTO user_roles (user_id, role_id, scope_key) VALUES (:u, :r, :o)", u=uid, r=role, o=org)
        token = tokens.issue(db, uid, "setup", None)
        db.commit()
    print(f"Organization {org}, user {uid}. Setup token (shown once): {token}")
