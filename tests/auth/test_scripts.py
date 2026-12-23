import pytest
from sqlalchemy.orm import Session

from app.db.session import get_engine
from scripts import create_super_admin, reset_super_admin
from tests.auth.conftest import PW, Client


def _role(world):
    return world.sql("SELECT id FROM roles WHERE organization_id IS NULL AND name = 'Super Admin'").scalar()


def test_second_super_admin_is_refused(world):
    root = world.mkuser(None, [_role(world)])
    with Session(get_engine()) as db, pytest.raises(SystemExit) as e:
        create_super_admin.create(db, "Second", f"second-{world.tag}@example.com", PW, world.settings)
    assert "already exists" in str(e.value)


def test_first_super_admin_is_created_hashed_and_audited(world):
    mine = ",".join(str(i) for i in world.users) or "0"
    others = world.sql(f"SELECT COUNT(*) FROM user_roles WHERE role_id = :r AND user_id NOT IN ({mine})", r=_role(world)).scalar()
    world.sql(f"DELETE FROM user_roles WHERE role_id = :r AND user_id IN ({mine})", r=_role(world))
    if others:
        pytest.skip("a Super Admin already exists in this database")
    email = f"first-{world.tag}@example.com"
    with Session(get_engine()) as db:
        uid = create_super_admin.create(db, "First", email, "purple tractor sings quietly at noon", world.settings)
    world.users.append(uid)
    row = world.sql("SELECT organization_id, password_hash FROM users WHERE id = :u", u=uid).one()
    assert row[0] is None and row[1].startswith("$argon2id$")
    assert world.sql("SELECT COUNT(*) FROM audit_logs WHERE user_id = :u AND action = 'super_admin.created'", u=uid).scalar() == 1
    world.sql("DELETE FROM user_roles WHERE user_id = :u", u=uid)


def test_reset_script_replaces_the_password_removes_mfa_and_signs_out(app, world):
    root = world.mkuser(None, [_role(world)])
    c = Client(app)
    assert c.login(root.email).status_code == 200
    world.sql("INSERT INTO user_mfa (user_id, totp_secret_enc) VALUES (:u, 'x')", u=root.id)
    with Session(get_engine()) as db:
        reset_super_admin.reset(db, root.email, "purple tractor sings quietly at noon", world.settings)
    assert c.get("/auth/me").status_code == 401
    assert world.sql("SELECT COUNT(*) FROM user_mfa WHERE user_id = :u", u=root.id).scalar() == 0
    assert Client(app).login(root.email, PW).status_code == 401
    assert Client(app).login(root.email, "purple tractor sings quietly at noon").status_code == 200


def test_reset_script_only_touches_platform_users(world, org):
    with Session(get_engine()) as db, pytest.raises(SystemExit):
        reset_super_admin.reset(db, org.admin.email, "purple tractor sings quietly at noon", world.settings)
