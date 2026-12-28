import base64
import json
import secrets

import pyotp
import pytest
from fastapi.testclient import TestClient

from app.services.auth import audit
from app.services.clients import authentication, credentials
from app.services.organizations import deletion
from tests.auth.conftest import Client, _fresh_throttle, app, deployment, login, mfa_app, org, world  # noqa: F401
from tests.organizations.conftest import root  # noqa: F401


def make(c, name=None, environment="sandbox", **extra):
    r = c.post("/clients", {"name": name or f"Shop {secrets.token_hex(3)}", "environment": environment, **extra})
    assert r.status_code == 201, r.text
    return r.json()["data"]


def basic(key_id, secret) -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"{key_id}:{secret}".encode()).decode()}


def me(app, key_id, secret, **kwargs):
    return TestClient(app, **kwargs).get("/api/v1/merchant/me", headers=basic(key_id, secret))


def code(r) -> str:
    return r.json()["error"]["code"]


def stale(world, user):
    world.sql("UPDATE sessions SET password_confirmed_at = NOW() - INTERVAL 11 MINUTE WHERE user_id = :u", u=user.id)


# ------------------------------------------------------------------ registration
def test_create_shows_the_secret_once_and_stores_only_its_hash(app, org, world):
    c = login(app, org.admin)
    made = make(c, website_url="http://localhost:3000/shop")
    secret = made["api_secret"]
    assert made["api_key_id"].startswith("mk_test_") and secret.startswith("sk_test_") and len(secret) == 51
    assert c.get(f"/clients/{made['id']}").headers["cache-control"].startswith("no-store")
    listed = c.get("/clients").json()["data"]
    assert listed["total"] == 1 and "api_secret" not in json.dumps(listed) and "hash" not in json.dumps(listed)
    stored = world.sql("SELECT * FROM clients WHERE id = :i", i=made["id"]).mappings().one()
    assert stored["api_secret_hash"] == credentials.secret_hash(secret)
    assert secret not in str(dict(stored))
    logged = world.sql("SELECT action, details FROM audit_logs WHERE organization_id = :o", o=org.id).all()
    assert "client.created" in str(logged) and secret not in str(logged)


def test_validation(app, org):
    c = login(app, org.admin)
    make(c, name="Online Store")
    assert code(c.post("/clients", {"name": "online store", "environment": "sandbox"})) == "NAME_UNAVAILABLE"
    for bad in ({"name": "x", "environment": "live"}, {"name": "x"}, {"environment": "sandbox"},
                {"name": "a\r\nb", "environment": "sandbox"}, {"name": " ", "environment": "sandbox"},
                {"name": "x", "environment": "sandbox", "organization_id": 1},
                {"name": "x", "environment": "sandbox", "api_key_id": "mine"}):
        assert c.post("/clients", bad).status_code == 422, bad
    for url in ("ftp://a.example", "javascript:alert(1)", "https://", "https://u:p@a.example",
                "https://a.example:99999", "https://[oops", "https://a b.example", "shop.example.com"):
        assert c.post("/clients", {"name": "u", "environment": "sandbox", "website_url": url}).status_code == 422, url
    with deployment(app, "production"):
        r = c.post("/clients", {"name": "p", "environment": "production", "website_url": "http://a.example"})
        assert code(r) == "HTTPS_REQUIRED"
        assert make(c, environment="production", website_url="https://a.example")["api_secret"].startswith("sk_live_")
    assert make(c, website_url="")["website_url"] is None


def test_update_changes_only_name_and_website(app, org):
    c = login(app, org.admin)
    first = make(c, name="One")
    with deployment(app, "production"):
        second = make(c, name="Two", environment="production")
    r = c.patch(f"/clients/{first['id']}", {"name": "Uno", "website_url": "http://a.example"})
    assert r.json()["data"]["name"] == "Uno" and r.json()["data"]["website_url"] == "http://a.example"
    assert c.patch(f"/clients/{first['id']}", {"website_url": None}).json()["data"]["website_url"] is None
    assert c.patch(f"/clients/{first['id']}", {"name": None}).status_code == 422
    assert c.patch(f"/clients/{first['id']}", {"name": "Two"}).status_code == 409
    assert c.patch(f"/clients/{first['id']}", {"environment": "production"}).status_code == 422
    assert c.patch(f"/clients/{first['id']}", {"status": "disabled"}).status_code == 422
    assert code(c.patch(f"/clients/{second['id']}", {"website_url": "http://a.example"})) == "HTTPS_REQUIRED"


def test_list_filters_and_pages(app, org):
    c = login(app, org.admin)
    ids = [make(c, name=n)["id"] for n in ("b", "a", "c")]
    with deployment(app, "production"):
        make(c, name="d", environment="production")
    c.post(f"/clients/{ids[0]}/disable")
    data = c.get("/clients?environment=sandbox&per_page=2&page=2").json()["data"]
    assert data["total"] == 3 and [x["name"] for x in data["items"]] == ["c"]
    assert [x["name"] for x in c.get("/clients?status=disabled").json()["data"]["items"]] == ["b"]
    assert c.get("/clients?per_page=101").status_code == 422


# ------------------------------------------------------------------ isolation and permissions
def test_another_organization_and_super_admin_cannot_reach_a_client(app, org, root, world):
    owner = login(app, org.admin)
    made = make(owner)
    other_id, role = world.mkorg()
    other = login(app, world.mkuser(other_id, [role]))
    path = f"/clients/{made['id']}"
    calls = [("get", path, None), ("patch", path, {"name": "stolen"}), ("post", path + "/disable", None),
             ("post", path + "/enable", None), ("post", path + "/rotate-secret", {"keep_old_secret": False}),
             ("post", path + "/revoke-old-secret", None)]
    for method, url, body in calls:
        kwargs = {} if method == "get" else {"json": body}
        assert getattr(other, method)(url, **kwargs).status_code == 404, url
        assert getattr(root, method)(url, **kwargs).status_code == 403, url
    assert other.get("/clients").json()["data"]["total"] == 0
    # Refused attempts leave no trace of a client action in the other organization.
    assert world.sql("SELECT COUNT(*) FROM audit_logs WHERE organization_id = :o AND action LIKE 'client.%'",
                     o=other_id).scalar() == 0
    assert root.get("/clients").status_code == 403
    assert root.post("/clients", {"name": "x", "environment": "sandbox"}).status_code == 403
    assert me(app, made["api_key_id"], made["api_secret"]).status_code == 200
    assert owner.get(path).json()["data"]["name"] == made["name"]


def test_each_action_needs_its_own_permission(app, org, world):
    made = make(login(app, org.admin))
    viewer = login(app, world.mkuser(org.id, [world.mkrole(org.id, "ClientViewer", ["clients.view"])]))
    path = f"/clients/{made['id']}"
    assert viewer.get(path).status_code == 200
    assert viewer.post("/clients", {"name": "x", "environment": "sandbox"}).status_code == 403
    assert viewer.patch(path, {"name": "x"}).status_code == 403
    assert viewer.post(path + "/disable").status_code == 403
    assert viewer.post(path + "/enable").status_code == 403
    assert viewer.post(path + "/rotate-secret", {"keep_old_secret": True}).status_code == 403
    assert viewer.post(path + "/revoke-old-secret").status_code == 403
    editor = login(app, world.mkuser(org.id, [world.mkrole(org.id, "Editor", ["clients.update"])]))
    assert editor.post(path + "/disable").status_code == 200
    assert editor.post(path + "/rotate-secret", {"keep_old_secret": True}).status_code == 403
    assert editor.get(path).status_code == 403


def test_fresh_password_and_csrf(app, org, world):
    c = login(app, org.admin)
    made = make(c)
    path = f"/clients/{made['id']}"
    assert c.post(path + "/disable", csrf=False).status_code == 403
    stale(world, org.admin)
    for url, body in (("/clients", {"name": "x", "environment": "sandbox"}), (path + "/enable", None),
                      (path + "/rotate-secret", {"keep_old_secret": True})):
        assert code(c.post(url, body)) == "PASSWORD_CONFIRMATION_REQUIRED", url
    # Stopping access stays quick.
    assert c.post(path + "/disable").status_code == 200
    assert c.post(path + "/revoke-old-secret").status_code == 200


@pytest.mark.parametrize("permission", ["clients.create", "clients.revoke_credentials"])
def test_holders_of_secret_permissions_need_a_second_factor(mfa_app, org, world, permission):
    user = world.mkuser(org.id, [world.mkrole(org.id, permission, ["clients.view", permission])])
    c = login(mfa_app, user)
    assert code(c.get("/clients")) == "MFA_REQUIRED"
    secret = c.post("/auth/mfa/enrol").json()["data"]["secret"]
    c.csrf = c.post("/auth/mfa/verify", {"code": pyotp.TOTP(secret).now()}).json()["data"]["csrf_token"]
    assert c.get("/clients").status_code == 200


def test_viewing_clients_alone_needs_no_second_factor(mfa_app, org, world):
    user = world.mkuser(org.id, [world.mkrole(org.id, "Looker", ["clients.view", "clients.update"])])
    assert login(mfa_app, user).get("/clients").status_code == 200


# ------------------------------------------------------------------ rotation
def test_rotation_keeps_the_old_secret_for_24_hours(app, org, world):
    c = login(app, org.admin)
    made = make(c)
    key, old, path = made["api_key_id"], made["api_secret"], f"/clients/{made['id']}"
    assert c.post(path + "/rotate-secret", {}).status_code == 422
    assert c.post(path + "/rotate-secret", {"keep_old_secret": "yes"}).status_code == 422
    r = c.post(path + "/rotate-secret", {"keep_old_secret": True}).json()["data"]
    new = r["api_secret"]
    assert new != old and r["api_key_id"] == key and r["old_secret_expires_at"] and r["credentials_rotated_at"]
    assert me(app, key, old).status_code == 200 and me(app, key, new).status_code == 200
    left = world.sql("SELECT TIMESTAMPDIFF(MINUTE, NOW(), previous_secret_expires_at) FROM clients WHERE id = :i",
                     i=made["id"]).scalar()
    assert 1438 <= left <= 1440
    world.sql("UPDATE clients SET previous_secret_expires_at = NOW() - INTERVAL 1 SECOND WHERE id = :i", i=made["id"])
    assert me(app, key, old).status_code == 401 and me(app, key, new).status_code == 200
    assert c.get(path).json()["data"]["old_secret_expires_at"] is None


def test_rotating_again_drops_the_oldest_and_old_secrets_can_be_revoked(app, org, world):
    c = login(app, org.admin)
    made = make(c)
    key, first, path = made["api_key_id"], made["api_secret"], f"/clients/{made['id']}"
    second = c.post(path + "/rotate-secret", {"keep_old_secret": True}).json()["data"]["api_secret"]
    third = c.post(path + "/rotate-secret", {"keep_old_secret": True}).json()["data"]["api_secret"]
    assert [me(app, key, s).status_code for s in (first, second, third)] == [401, 200, 200]
    assert c.post(path + "/revoke-old-secret").json()["data"]["old_secret_expires_at"] is None
    assert [me(app, key, s).status_code for s in (second, third)] == [401, 200]
    assert c.post(path + "/revoke-old-secret").status_code == 200
    fourth = c.post(path + "/rotate-secret", {"keep_old_secret": False}).json()["data"]["api_secret"]
    assert [me(app, key, s).status_code for s in (third, fourth)] == [401, 200]
    actions = [r[0] for r in world.sql("SELECT action FROM audit_logs WHERE organization_id = :o", o=org.id)]
    assert actions.count("client.secret_rotated") == 3 and actions.count("client.old_secret_revoked") == 1


# ------------------------------------------------------------------ merchant authentication
def test_merchant_me(app, org, world):
    made = make(login(app, org.admin), name="Till")
    r = me(app, made["api_key_id"], made["api_secret"])
    assert r.json()["data"] == {"name": "Till", "environment": "sandbox"}
    used = "SELECT last_used_at, updated_at FROM clients WHERE id = :i"
    first = world.sql(used, i=made["id"]).one()
    assert first[0] is not None
    world.sql("UPDATE clients SET last_used_at = last_used_at - INTERVAL 30 SECOND, updated_at = updated_at"
              " WHERE id = :i", i=made["id"])
    before = world.sql(used, i=made["id"]).one()
    me(app, made["api_key_id"], made["api_secret"])
    assert world.sql(used, i=made["id"]).one() == before  # not rewritten within a minute
    world.sql("UPDATE clients SET last_used_at = NOW() - INTERVAL 5 MINUTE, updated_at = updated_at"
              " WHERE id = :i", i=made["id"])
    me(app, made["api_key_id"], made["api_secret"])
    after = world.sql(used, i=made["id"]).one()
    assert after[0] >= first[0] and after[1] == first[1]  # using a client is not an update


def test_bad_credentials_all_look_the_same(app, org):
    c = login(app, org.admin)
    made, other = make(c), make(c)
    key, secret = made["api_key_id"], made["api_secret"]
    http = TestClient(app)
    headers = [
        basic(key, secret + "x"), basic(key, other["api_secret"]), basic("mk_test_" + "0" * 32, secret),
        basic(key.upper(), secret), basic(key + " ", secret), basic(key, ""), basic("nonsense", secret),
        {"Authorization": "Bearer " + secret}, {"Authorization": "Basic !!!"}, {"Authorization": "Basic"},
        {"Authorization": "Basic " + base64.b64encode(b"\xff\xfe:x").decode()},
        {"Authorization": "Basic " + "A" * 600},
    ]
    for h in headers:
        r = http.get("/api/v1/merchant/me", headers=h)
        assert r.status_code == 401 and code(r) == "INVALID_CREDENTIALS", h
        assert r.headers["www-authenticate"].startswith("Basic realm=")
        assert secret not in r.text
    assert http.get("/api/v1/merchant/me").status_code == 401
    assert http.get(f"/api/v1/merchant/me?key={key}&secret={secret}").status_code == 401
    assert c.get("/merchant/me").status_code == 401  # a dashboard session is not a merchant credential


def test_disabled_and_inactive_are_refused_only_to_the_right_secret(app, org, root, world):
    c = login(app, org.admin)
    made = make(c)
    key, secret, path = made["api_key_id"], made["api_secret"], f"/clients/{made['id']}"
    assert c.post(path + "/disable").json()["data"]["status"] == "disabled"
    assert c.post(path + "/disable").status_code == 200
    assert code(me(app, key, secret)) == "CLIENT_DISABLED" and me(app, key, "wrong").status_code == 401
    assert c.post(path + "/enable").json()["data"]["status"] == "active"
    assert me(app, key, secret).status_code == 200
    for state in ("suspended", "pending_deletion", "erased"):
        world.sql("UPDATE organizations SET status = :s WHERE id = :i", s=state, i=org.id)
        assert code(me(app, key, secret)) == "ORGANIZATION_INACTIVE", state
        assert me(app, key, "wrong").status_code == 401
    world.sql("UPDATE organizations SET status = 'active' WHERE id = :i", i=org.id)
    actions = [r[0] for r in world.sql("SELECT action FROM audit_logs WHERE organization_id = :o", o=org.id)]
    assert actions.count("client.disabled") == 1 and actions.count("client.enabled") == 1


def test_suspension_by_the_platform_stops_merchants(app, org, root):
    made = make(login(app, org.admin))
    assert root.post(f"/platform/organizations/{org.id}/suspend", {"reason": "unpaid"}).status_code == 200
    assert code(me(app, made["api_key_id"], made["api_secret"])) == "ORGANIZATION_INACTIVE"
    assert root.post(f"/platform/organizations/{org.id}/reactivate").status_code == 200
    assert me(app, made["api_key_id"], made["api_secret"]).status_code == 200


def test_production_requires_https(world, app, org):
    made = make(login(app, org.admin))
    settings = app.state.settings
    app.state.settings = settings.model_copy(update={"app_env": "production"})
    try:
        plain = me(app, made["api_key_id"], made["api_secret"])
        secure = me(app, made["api_key_id"], made["api_secret"], base_url="https://testserver")
    finally:
        app.state.settings = settings
    assert code(plain) == "HTTPS_REQUIRED" and secure.status_code == 200


# ------------------------------------------------------------------ failure limits
def test_failures_are_limited_without_locking_anyone_out(app, org, world):
    made = make(login(app, org.admin))
    key, secret = made["api_key_id"], made["api_secret"]
    results = [me(app, key, "wrong").status_code for _ in range(authentication.FAILURE_LIMIT + 5)]
    assert results == [401] * authentication.FAILURE_LIMIT + [429] * 5
    r = me(app, key, "wrong")
    assert r.headers["retry-after"] == "900"
    rows = world.sql("SELECT COUNT(*) FROM login_attempts WHERE email = 'merchant:auth'"
                     " AND ip_address = 'testclient'").scalar()
    assert rows == authentication.FAILURE_LIMIT
    assert me(app, key, secret).status_code == 200                  # the right secret still works
    assert Client(app).login(org.admin.email).status_code == 200    # and so do dashboard logins


# ------------------------------------------------------------------ erasure and audit
def test_erasing_an_organization_kills_both_secrets(app, org, world):
    from sqlalchemy.orm import Session
    from app.db.session import get_engine
    c = login(app, org.admin)
    made = make(c, website_url="https://a.example")
    new = c.post(f"/clients/{made['id']}/rotate-secret", {"keep_old_secret": True}).json()["data"]["api_secret"]
    with Session(get_engine()) as db:
        deletion.erase(db, org.id)
        db.commit()
    for secret in (made["api_secret"], new):
        assert me(app, made["api_key_id"], secret).status_code == 401
    row = world.sql("SELECT api_secret_hash, previous_secret_hash, previous_secret_expires_at, status, website_url"
                    " FROM clients WHERE id = :i", i=made["id"]).one()
    assert tuple(row) == ("erased", None, None, "disabled", None)
