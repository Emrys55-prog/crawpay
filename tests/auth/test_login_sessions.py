import hashlib

from tests.auth.conftest import PW, Client, login


def test_login_sets_a_hardened_cookie_and_stores_only_a_hash(app, org, world):
    c = Client(app)
    r = c.login(org.admin.email)
    assert r.status_code == 200 and r.json()["data"]["csrf_token"]
    header = r.headers["set-cookie"].lower()
    assert "httponly" in header and "samesite=strict" in header and "path=/" in header and "domain" not in header
    token = c.http.cookies["crawpay_sandbox_session"]
    assert len(token) >= 40
    rows = world.sql("SELECT id FROM sessions WHERE user_id = :u", u=org.admin.id).all()
    assert [r[0] for r in rows] == [hashlib.sha256(token.encode()).hexdigest()]


def test_wrong_password_and_unknown_email_look_identical(app, org):
    a = Client(app).login(org.admin.email, "wrong password entirely 123")
    b = Client(app).login("nobody-here@example.invalid", PW)
    assert (a.status_code, a.json()["message"], a.json()["error"]["code"]) == (b.status_code, b.json()["message"], b.json()["error"]["code"]) == (401, "Incorrect email or password.", "INVALID_CREDENTIALS")


def test_disabled_users_and_suspended_organizations_cannot_log_in(app, org, world):
    off = world.mkuser(org.id, [org.viewer_role], status="disabled")
    assert Client(app).login(off.email).status_code == 401
    other, _ = world.mkorg()
    user = world.mkuser(other)
    world.sql("UPDATE organizations SET status = 'suspended' WHERE id = :o", o=other)
    assert Client(app).login(user.email).status_code == 401


def test_a_user_without_a_password_cannot_log_in(app, org, world):
    invited = world.mkuser(org.id, password=None)
    assert Client(app).login(invited.email, "").status_code in (401, 422)
    assert Client(app).login(invited.email, PW).status_code == 401


def test_cross_origin_and_non_json_logins_are_refused(app, org):
    body = {"email": org.admin.email, "password": PW}
    c = Client(app).http
    assert c.post("/api/v1/auth/login", json=body, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.post("/api/v1/auth/login", json=body, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert c.post("/api/v1/auth/login", json=body, headers={"Sec-Fetch-Site": "", "Origin": "https://evil.example"}).status_code == 403
    r = c.post("/api/v1/auth/login", content=b'{"email":"a","password":"b"}', headers={"Content-Type": "text/plain"})
    assert r.status_code == 415


def test_origin_header_is_the_fallback_when_fetch_metadata_is_missing(app, org):
    c = Client(app).http
    c.headers.pop("Sec-Fetch-Site")
    ok = c.post("/api/v1/auth/login", json={"email": org.admin.email, "password": PW}, headers={"Origin": "http://testserver"})
    assert ok.status_code == 200
    assert c.post("/api/v1/auth/login", json={"email": org.admin.email, "password": PW}).status_code == 403


def test_me_logout_and_the_token_stops_working(app, org):
    c = login(app, org.admin)
    me = c.get("/auth/me").json()["data"]
    assert me["user"]["email"] == org.admin.email and "users.create" in me["permissions"]
    assert c.post("/auth/logout").status_code == 200
    assert c.get("/auth/me").status_code == 401


def test_requests_without_a_cookie_are_rejected_everywhere(app):
    c = Client(app)
    for path in ("/auth/me", "/users", "/roles", "/permissions"):
        assert c.get(path).status_code == 401


def test_state_changing_calls_need_the_csrf_token(app, org):
    c = login(app, org.admin)
    assert c.post("/auth/confirm-password", {"password": PW}, csrf=False).status_code == 403
    c.csrf = "0" * 64
    assert c.post("/auth/confirm-password", {"password": PW}).status_code == 403
    c.csrf = c.get("/auth/me").json()["data"]["csrf_token"]
    assert c.post("/auth/confirm-password", {"password": PW}).status_code == 200


def test_csrf_token_belongs_to_its_own_session(app, org):
    a, b = login(app, org.admin), login(app, org.manager)
    a.csrf = b.csrf
    assert a.post("/auth/confirm-password", {"password": PW}).status_code == 403


def test_expired_and_idle_sessions_are_refused(app, org, world):
    c = login(app, org.admin)
    world.sql("UPDATE sessions SET expires_at = NOW() - INTERVAL 1 SECOND WHERE user_id = :u", u=org.admin.id)
    assert c.get("/auth/me").status_code == 401
    c = login(app, org.admin)
    world.sql("UPDATE sessions SET last_activity = NOW() - INTERVAL 31 MINUTE WHERE user_id = :u", u=org.admin.id)
    assert c.get("/auth/me").status_code == 401
    assert world.sql("SELECT COUNT(*) FROM sessions WHERE user_id = :u AND expires_at > NOW()", u=org.admin.id).scalar() == 0


def test_activity_slides_the_idle_window(app, org, world):
    c = login(app, org.admin)
    world.sql("UPDATE sessions SET last_activity = NOW() - INTERVAL 29 MINUTE WHERE user_id = :u", u=org.admin.id)
    assert c.get("/auth/me").status_code == 200
    assert world.sql("SELECT TIMESTAMPDIFF(MINUTE, last_activity, NOW()) FROM sessions WHERE user_id = :u", u=org.admin.id).scalar() < 2


def test_platform_users_have_a_shorter_idle_limit(app, world):
    root = world.mkuser(None)
    c = login(app, root)
    world.sql("UPDATE sessions SET last_activity = NOW() - INTERVAL 16 MINUTE WHERE user_id = :u", u=root.id)
    assert c.get("/auth/me").status_code == 401


def test_a_token_from_before_login_is_not_reused(app, org, world):
    c = login(app, org.admin)
    before = c.http.cookies["crawpay_sandbox_session"]
    assert c.login(org.admin.email).status_code == 200
    assert c.http.cookies["crawpay_sandbox_session"] != before
    assert world.sql("SELECT COUNT(*) FROM sessions WHERE id = :i", i=hashlib.sha256(before.encode()).hexdigest()).scalar() == 0


def test_disabling_a_user_or_suspending_the_organization_ends_access_at_once(app, org, world):
    c = login(app, org.viewer)
    world.sql("UPDATE users SET status = 'disabled' WHERE id = :u", u=org.viewer.id)
    assert c.get("/auth/me").status_code == 401
    world.sql("UPDATE users SET status = 'active' WHERE id = :u", u=org.viewer.id)
    c = login(app, org.viewer)
    world.sql("UPDATE organizations SET status = 'suspended' WHERE id = :o", o=org.id)
    assert c.get("/auth/me").status_code == 401


def test_changing_the_password_signs_everything_else_out(app, org, world):
    a, b = login(app, org.manager), login(app, org.manager)
    assert a.post("/auth/change-password", {"current_password": "not the password at all", "new_password": "another long passphrase 77"}).status_code == 401
    r = a.post("/auth/change-password", {"current_password": PW, "new_password": "another long passphrase 77"})
    assert r.status_code == 200
    a.csrf = r.json()["data"]["csrf_token"]
    assert a.get("/auth/me").status_code == 200 and b.get("/auth/me").status_code == 401
    assert Client(app).login(org.manager.email, PW).status_code == 401
    assert Client(app).login(org.manager.email, "another long passphrase 77").status_code == 200
    assert a.post("/auth/change-password", {"current_password": "another long passphrase 77", "new_password": "short"}).status_code == 422


def test_login_and_audit_trail_hold_no_secrets(app, org, world):
    Client(app).login(org.admin.email, "bad password number one")
    login(app, org.admin)
    rows = world.sql("SELECT action, COALESCE(details, '') FROM audit_logs WHERE user_id = :u", u=org.admin.id).all()
    assert {"login.failed", "login.succeeded"} <= {r[0] for r in rows}
    assert not any("password" in r[1].lower() or "bad password" in r[1] for r in rows)
