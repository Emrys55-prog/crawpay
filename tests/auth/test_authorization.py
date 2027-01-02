import pytest
from sqlalchemy import text

from app.api import auth as auth_module
from app.api.security import current_user, pending_session, require_merchant, quiet_session
from fastapi.routing import iter_route_contexts
from tests.auth.conftest import PW, Client, login

NEW = "a good long passphrase 42"


def _denied(world, user_id):
    return world.sql("SELECT COUNT(*) FROM audit_logs WHERE user_id = :u AND action = 'access.denied'", u=user_id).scalar()


def test_viewer_can_read_but_not_write_and_the_refusal_is_audited(app, org, world):
    c = login(app, org.viewer)
    assert c.get("/users").status_code == 200 and c.get("/roles").status_code == 200 and c.get("/permissions").status_code == 200
    r = c.post("/users", {"name": "X", "email": "x@example.com", "role_ids": []})
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
    assert c.post("/roles", {"name": "R", "permissions": []}).status_code == 403
    assert _denied(world, org.viewer.id) == 2    # committed even though the requests failed


def test_other_organizations_records_look_like_they_do_not_exist(app, org, world):
    other = world.mkorg()
    foreign = world.mkuser(other[0], [other[1]])
    foreign_role = world.mkrole(other[0], "Theirs", ["users.view"])
    c = login(app, org.admin)
    assert foreign.id not in [u["id"] for u in c.get("/users").json()["data"]]
    for call in (c.patch(f"/users/{foreign.id}", {"name": "Hacked"}), c.put(f"/users/{foreign.id}/roles", {"role_ids": []}),
                 c.post(f"/users/{foreign.id}/setup-link"), c.post(f"/users/{foreign.id}/reset-mfa"),
                 c.patch(f"/roles/{foreign_role}", {"name": "Hacked"}), c.delete(f"/roles/{foreign_role}")):
        assert call.status_code == 404
    assert c.put(f"/users/{org.viewer.id}/roles", {"role_ids": [foreign_role]}).status_code == 404
    assert world.sql("SELECT name FROM users WHERE id = :u", u=foreign.id).scalar() == "Test User"


def test_platform_users_only_ever_hold_platform_permissions(app, world):
    role = world.sql("SELECT id FROM roles WHERE organization_id IS NULL AND name = 'Super Admin'").scalar()
    root = world.mkuser(None, [role])
    c = login(app, root)
    perms = c.get("/auth/me").json()["data"]["permissions"]
    assert perms and all(p.startswith(("organizations.", "platform.")) for p in perms)
    assert c.get("/users").status_code == 403 and c.get("/roles").status_code == 403


def test_nobody_can_grant_what_they_do_not_hold(app, org, world):
    c = login(app, org.manager)
    roles_before = world.sql("SELECT COUNT(*) FROM roles WHERE organization_id = :o", o=org.id).scalar()
    r = c.post("/roles", {"name": "Sneaky", "permissions": ["users.view", "payments.configure"]})
    assert r.status_code == 403 and r.json()["error"]["code"] == "ESCALATION_REFUSED"
    assert world.sql("SELECT COUNT(*) FROM roles WHERE organization_id = :o", o=org.id).scalar() == roles_before
    assert c.put(f"/users/{org.viewer.id}/roles", {"role_ids": [org.admin_role]}).status_code == 403
    r = c.post("/users", {"name": "Boss", "email": f"boss-{world.tag}@example.com", "role_ids": [org.admin_role]})
    assert r.status_code == 403
    assert world.sql("SELECT COUNT(*) FROM users WHERE email = :e", e=f"boss-{world.tag}@example.com").scalar() == 0
    assert _denied(world, org.manager.id) == 3


def test_nobody_can_act_on_someone_with_more_power(app, org):
    c = login(app, org.manager)
    assert c.patch(f"/users/{org.admin.id}", {"name": "Renamed"}).status_code == 403
    assert c.patch(f"/users/{org.admin.id}", {"status": "disabled"}).status_code == 403
    assert c.post(f"/users/{org.admin.id}/setup-link").status_code == 403
    assert c.post(f"/users/{org.admin.id}/reset-mfa").status_code == 403
    assert c.put(f"/users/{org.admin.id}/roles", {"role_ids": []}).status_code == 403


def test_you_cannot_change_your_own_roles_or_disable_yourself(app, org):
    m = login(app, org.manager)
    assert m.put(f"/users/{org.manager.id}/roles", {"role_ids": [org.manager_role, org.viewer_role]}).status_code == 403
    assert m.patch(f"/users/{org.manager.id}", {"status": "disabled"}).status_code == 403
    a = login(app, org.admin)
    assert a.patch(f"/users/{org.admin.id}", {"status": "disabled"}).status_code == 403
    assert a.post(f"/users/{org.admin.id}/setup-link").status_code == 403


def test_built_in_roles_are_untouchable(app, org):
    c = login(app, org.admin)
    assert c.patch(f"/roles/{org.admin_role}", {"permissions": ["users.view"]}).status_code == 403
    assert c.patch(f"/roles/{org.admin_role}", {"name": "Owner"}).status_code == 403
    assert c.delete(f"/roles/{org.admin_role}").status_code == 403
    assert any(r["name"] == "Client Admin" and r["is_system"] for r in c.get("/roles").json()["data"])


def test_an_organization_always_keeps_one_client_admin(app, org, world):
    everything = [r[0] for r in world.sql("SELECT name FROM permissions WHERE scope = 'organization'")]
    power = world.mkrole(org.id, "Everything", everything)
    boss = world.mkuser(org.id, [power])
    c = login(app, boss)
    assert c.patch(f"/users/{org.admin.id}", {"status": "disabled"}).status_code == 409
    assert c.put(f"/users/{org.admin.id}/roles", {"role_ids": [org.viewer_role]}).status_code == 409
    second = world.mkuser(org.id, [org.admin_role])
    assert c.patch(f"/users/{second.id}", {"status": "disabled"}).status_code == 200   # one admin still remains
    assert c.patch(f"/users/{org.admin.id}", {"status": "disabled"}).status_code == 409


def test_an_invited_admin_who_never_set_a_password_does_not_count(app, org, world):
    everything = [r[0] for r in world.sql("SELECT name FROM permissions WHERE scope = 'organization'")]
    boss = world.mkuser(org.id, [world.mkrole(org.id, "Everything", everything)])
    world.mkuser(org.id, [org.admin_role], password=None)
    assert login(app, boss).patch(f"/users/{org.admin.id}", {"status": "disabled"}).status_code == 409


def test_disabling_a_user_signs_them_out(app, org):
    victim = login(app, org.viewer)
    assert login(app, org.manager).patch(f"/users/{org.viewer.id}", {"status": "disabled"}).status_code == 200
    assert victim.get("/auth/me").status_code == 401


def test_sensitive_actions_need_a_recent_password_confirmation(app, org, world):
    c = login(app, org.admin)
    world.sql("UPDATE sessions SET password_confirmed_at = NOW() - INTERVAL 20 MINUTE WHERE user_id = :u", u=org.admin.id)
    r = c.put(f"/users/{org.viewer.id}/roles", {"role_ids": [org.viewer_role]})
    assert r.status_code == 403 and r.json()["error"]["code"] == "PASSWORD_CONFIRMATION_REQUIRED"
    assert c.post("/auth/confirm-password", {"password": "wrong wrong wrong 1234"}).status_code == 401
    assert c.post("/auth/confirm-password", {"password": PW}).status_code == 200
    assert c.put(f"/users/{org.viewer.id}/roles", {"role_ids": [org.viewer_role]}).status_code == 200


def test_role_crud_and_validation(app, org, world):
    c = login(app, org.admin)
    made = c.post("/roles", {"name": "Support", "description": "d", "permissions": ["users.view", "transactions.view"]})
    assert made.status_code == 201 and made.json()["data"]["permissions"] == ["transactions.view", "users.view"]
    rid = made.json()["data"]["id"]
    assert c.post("/roles", {"name": "Support", "permissions": []}).status_code == 409
    assert c.post("/roles", {"name": "Bad", "permissions": ["organizations.create"]}).status_code == 422   # platform permission
    assert c.post("/roles", {"name": "Bad2", "permissions": ["nope.nope"]}).status_code == 422
    assert c.patch(f"/roles/{rid}", {"permissions": ["users.view"]}).json()["data"]["permissions"] == ["users.view"]
    assert c.put(f"/users/{org.viewer.id}/roles", {"role_ids": [rid]}).status_code == 200
    assert c.delete(f"/roles/{rid}").status_code == 409
    c.put(f"/users/{org.viewer.id}/roles", {"role_ids": [org.viewer_role]})
    assert c.delete(f"/roles/{rid}").status_code == 200
    assert c.post("/roles", {"name": "Extra", "permissions": [], "is_system": True}).status_code == 422


def test_creating_users(app, org, world):
    c = login(app, org.admin)
    mail = f"Mixed.Case-{world.tag}@Example.com"
    r = c.post("/users", {"name": "Mixed", "email": mail, "role_ids": [org.viewer_role]})
    assert r.status_code == 201
    world.users.append(r.json()["data"]["id"])
    assert world.sql("SELECT email FROM users WHERE id = :u", u=r.json()["data"]["id"]).scalar() == mail.lower()
    dup = c.post("/users", {"name": "Dup", "email": mail.upper(), "role_ids": []})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "EMAIL_UNAVAILABLE"
    users = {u["email"]: u for u in c.get("/users").json()["data"]}
    assert users[mail.lower()]["password_set"] is False
    assert "password_hash" not in str(users) and "setup_token" not in str(users)


def test_manager_cannot_assign_roles_when_creating_without_roles_assign(app, org, world):
    lacking = world.mkuser(org.id, [world.mkrole(org.id, "Creator", ["users.view", "users.create"])])
    c = login(app, lacking)
    assert c.post("/users", {"name": "N", "email": f"n-{world.tag}@example.com", "role_ids": [org.viewer_role]}).status_code == 403


def test_request_bodies_reject_unknown_fields(app, org):
    c = login(app, org.admin)
    assert c.post("/users", {"name": "N", "email": "n@example.com", "role_ids": [], "organization_id": 1}).status_code == 422
    assert c.patch(f"/users/{org.viewer.id}", {"organization_id": 1}).status_code == 422


def test_responses_are_not_cacheable(app, org):
    assert login(app, org.admin).get("/auth/me").headers["cache-control"].startswith("no-store")


def test_every_route_is_protected_unless_explicitly_public(app):
    def depends_on(dependant, targets):
        return any(d.call in targets or depends_on(d, targets) for d in dependant.dependencies)

    public = {(m, p) for m, p in auth_module.PUBLIC}
    outside_api, checked = [], set()
    # iter_route_contexts looks inside included routers; app.routes alone does not show their routes.
    for route in iter_route_contexts(app.routes):
        path, methods = getattr(route, "path", None), getattr(route, "methods", None)
        dependant = getattr(route, "dependant", None)
        if path is None or methods is None or dependant is None:
            continue
        for method in methods - {"HEAD", "OPTIONS"}:
            if not path.startswith("/api/v1"):
                outside_api.append(path)
                continue
            checked.add((method, path))
            # Safaricom's results (named by a secret token) and the live-account form have no login.
            if (method, path) in {("POST", "/api/v1/callbacks/stk/{token}"), ("POST", "/api/v1/live-requests")}:
                continue
            if (method, path) not in public:
                guards = {require_merchant} if path.startswith("/api/v1/merchant/") else {pending_session, current_user, quiet_session}
                assert depends_on(dependant, guards), f"{method} {path} is unprotected"
    # Guards against this test silently checking nothing.
    assert {("GET", "/api/v1/users"), ("POST", "/api/v1/clients"), ("GET", "/api/v1/merchant/me")} <= checked
    assert public <= checked
    assert set(outside_api) <= {"/health", "/health/db", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/health/live", "/health/ready", "/favicon.ico", "/link", "/upgrade", "/go-live", "/", "/app", "/payment-receipt/{transaction_id}"}, outside_api


def test_the_public_list_is_exactly_login_setup_and_recovery(app):
    assert set(auth_module.PUBLIC) == {("POST", "/api/v1/auth/login"), ("POST", "/api/v1/auth/setup-password"),
                                       ("POST", "/api/v1/auth/recovery-request"), ("POST", "/api/v1/auth/recovery-confirm")}
