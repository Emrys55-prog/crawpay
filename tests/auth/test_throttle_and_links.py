import pyotp  # noqa: F401  (kept so a missing dependency fails here first)

from tests.auth.conftest import PW, Client, login

BAD = "definitely not the password 1"


def test_sixth_failure_from_one_address_is_refused_even_with_the_right_password(app, org):
    c = Client(app)
    assert [c.login(org.viewer.email, BAD).status_code for _ in range(5)] == [401] * 5
    r = c.login(org.viewer.email, BAD)
    assert r.status_code == 429 and r.headers["retry-after"] == "900" and r.json()["error"]["code"] == "RATE_LIMITED"
    assert c.login(org.viewer.email, PW).status_code == 429


def test_refused_attempts_are_not_counted_against_the_account(app, org, world):
    c = Client(app)
    for _ in range(30):
        c.login(org.viewer.email, BAD)
    n = world.sql("SELECT COUNT(*) FROM login_attempts WHERE email = :e", e=org.viewer.email).scalar()
    assert n <= 6


def test_unknown_emails_are_throttled_too(app):
    c = Client(app)
    codes = [c.login("ghost-throttle@example.invalid", BAD).status_code for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5:] == [429, 429]


def test_one_address_cannot_try_many_accounts(app, org):
    c = Client(app)
    codes = [c.login(f"nobody{i}-throttle@example.invalid", BAD).status_code for i in range(23)]
    assert codes[:20] == [401] * 20 and set(codes[20:]) == {429}


def test_a_successful_login_clears_the_failure_count(app, org):
    c = Client(app)
    for _ in range(4):
        c.login(org.viewer.email, BAD)
    assert c.login(org.viewer.email, PW).status_code == 200
    for _ in range(4):
        assert c.login(org.viewer.email, BAD).status_code == 401


def test_a_failed_login_is_recorded_even_though_the_request_errors(app, org, world):
    Client(app).login(org.viewer.email, BAD)
    assert world.sql("SELECT COUNT(*) FROM login_attempts WHERE email = :e AND succeeded = 0", e=org.viewer.email).scalar() == 1


def test_a_hundred_consecutive_failures_disable_the_password_until_reset(app, org, world):
    for i in range(101):
        world.sql("INSERT INTO login_attempts (email, ip_address, succeeded, attempted_at) VALUES (:e, :ip, 0, NOW() - INTERVAL 2 HOUR)",
                  e=org.viewer.email, ip=f"10.1.0.{i % 250}")
    assert Client(app).login(org.viewer.email, PW).status_code == 429
    world.sql("UPDATE users SET password_changed_at = NOW() WHERE id = :u", u=org.viewer.id)  # what a reset does
    assert Client(app).login(org.viewer.email, PW).status_code == 200


def _invite(app, org, world, role=None):
    admin = login(app, org.admin)
    r = admin.post("/users", {"name": "New Person", "email": f"new-{world.tag}-{len(world.users)}@example.com",
                              "role_ids": [role or org.viewer_role]})
    assert r.status_code == 201, r.text
    uid = r.json()["data"]["id"]
    world.users.append(uid)
    return uid, r.json()["data"]["setup_token"], admin


def test_setup_link_flow(app, org, world):
    uid, token, _ = _invite(app, org, world)
    email = world.sql("SELECT email FROM users WHERE id = :u", u=uid).scalar()
    assert Client(app).login(email, PW).status_code == 401  # no password yet
    anon = Client(app)
    weak = anon.post("/auth/setup-password", {"token": token, "password": "short"}, csrf=False)
    assert weak.status_code == 422                          # a weak password does not spend the link
    assert anon.post("/auth/setup-password", {"token": token, "password": "a good long passphrase 42"}, csrf=False).status_code == 200
    assert anon.post("/auth/setup-password", {"token": token, "password": "another good passphrase 43"}, csrf=False).status_code == 400
    assert Client(app).login(email, "a good long passphrase 42").status_code == 200
    stored = world.sql("SELECT token_hash FROM user_tokens WHERE user_id = :u", u=uid).scalar()
    assert token not in stored and len(stored) == 64


def test_links_expire_and_a_new_link_replaces_the_old_one(app, org, world):
    uid, token, admin = _invite(app, org, world)
    world.sql("UPDATE user_tokens SET expires_at = NOW() - INTERVAL 1 MINUTE WHERE user_id = :u", u=uid)
    assert Client(app).post("/auth/setup-password", {"token": token, "password": "a good long passphrase 42"}, csrf=False).status_code == 400
    newer = admin.post(f"/users/{uid}/setup-link").json()["data"]["setup_token"]
    newest = admin.post(f"/users/{uid}/setup-link").json()["data"]["setup_token"]
    c = Client(app)
    assert c.post("/auth/setup-password", {"token": newer, "password": "a good long passphrase 42"}, csrf=False).status_code == 400
    assert c.post("/auth/setup-password", {"token": newest, "password": "a good long passphrase 42"}, csrf=False).status_code == 200


def test_reset_link_ends_existing_sessions(app, org, world):
    victim = login(app, org.manager)
    admin = login(app, org.admin)
    token = admin.post(f"/users/{org.manager.id}/setup-link").json()["data"]["setup_token"]
    Client(app).post("/auth/setup-password", {"token": token, "password": "a good long passphrase 42"}, csrf=False)
    assert victim.get("/auth/me").status_code == 401
