import secrets

from app.services.organizations import worker
from tests.auth.conftest import PW, Client, login

NEW = "purple tractor sings quietly at noon"
CREDS = {"shortcode": "174379", "till_number": "174379", "transaction_type": "CustomerPayBillOnline",
         "consumer_key": "consumerkey-ABCD1234", "consumer_secret": "consumer-secret-value", "passkey": "passkey-value-123456"}
REGISTRY = {"id", "name", "reference", "contact_email", "contact_phone", "status", "created_at", "updated_at",
            "setup_complete"}


def new_org(root, world, **extra):
    tag = secrets.token_hex(4)
    body = {"name": f"__t_{world.tag}_{tag}", "contact_email": f"c{tag}-{world.tag}@example.com",
            "admin_name": "Ada Admin", "admin_email": f"a{tag}-{world.tag}@example.com", **extra}
    r = root.post("/platform/organizations", body)
    if r.status_code == 201:
        world.orgs.append(r.json()["data"]["id"])
        world.users.append(world.sql("SELECT id FROM users WHERE email = :e", e=body["admin_email"]).scalar())
    return r, body


def status_of(world, org_id):
    return world.sql("SELECT status FROM organizations WHERE id = :i", i=org_id).scalar()


def due(app, world, table, column, org_id):
    world.sql(f"UPDATE {table} SET {column} = NOW() - INTERVAL 1 SECOND WHERE organization_id = :o", o=org_id)
    worker.run_due(app.state.settings, app.state.mailer)


# ------------------------------------------------------------------ registry
def test_create_invite_and_first_setup(app, world, root, outbox):
    r, body = new_org(root, world)
    assert r.status_code == 201, r.text
    data = r.json()["data"]
    assert set(data) == REGISTRY | {"setup_token"} and data["setup_complete"] is False
    assert outbox.token(body["admin_email"], "setup") == data["setup_token"]
    assert Client(app).post("/auth/setup-password", {"token": data["setup_token"], "password": NEW}).status_code == 200
    admin = Client(app)
    assert admin.login(body["admin_email"], NEW).status_code == 200
    assert "organization.delete" in admin.get("/auth/me").json()["data"]["permissions"]
    assert root.get(f"/platform/organizations/{data['id']}").json()["data"]["setup_complete"] is True
    r = root.post(f"/platform/organizations/{data['id']}/admin-invite", {"name": "Me", "email": "me@example.com"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "SETUP_COMPLETE"


def test_failed_create_leaves_nothing(world, root, outbox):
    r, body = new_org(root, world)
    assert r.status_code == 201
    before = world.sql("SELECT COUNT(*) FROM organizations").scalar()
    r, _ = new_org(root, world, admin_email=body["admin_email"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "EMAIL_UNAVAILABLE"
    r, _ = new_org(root, world, name=body["name"].upper())
    assert r.status_code == 409 and r.json()["error"]["code"] == "NAME_UNAVAILABLE"
    assert world.sql("SELECT COUNT(*) FROM organizations").scalar() == before
    assert new_org(root, world, name="Bad\r\nBcc: x@example.com")[0].status_code == 422


def test_pending_invite_can_be_corrected(app, world, root, outbox):
    r, body = new_org(root, world)
    org_id, old = r.json()["data"]["id"], r.json()["data"]["setup_token"]
    email = f"fixed-{world.tag}@example.com"
    r = root.post(f"/platform/organizations/{org_id}/admin-invite", {"name": "Ada", "email": email})
    assert r.status_code == 200
    assert Client(app).post("/auth/setup-password", {"token": old, "password": NEW}).status_code == 400
    assert Client(app).post("/auth/setup-password", {"token": r.json()["data"]["setup_token"], "password": NEW}).status_code == 200
    assert Client(app).login(email, NEW).status_code == 200


def test_production_never_returns_the_token(app, world, root, outbox):
    settings = app.state.settings
    app.state.settings = settings.model_copy(update={"app_env": "production"})
    try:
        root.http.cookies.set(app.state.settings.session_cookie_name, root.http.cookies.get(settings.session_cookie_name))
        r, body = new_org(root, world)
    finally:
        app.state.settings = settings
    assert r.status_code == 201 and "setup_token" not in r.text and outbox.token(body["admin_email"], "setup")


def test_list_search_update_and_boundaries(app, world, root, org, outbox):
    r, body = new_org(root, world)
    org_id = r.json()["data"]["id"]
    found = root.get(f"/platform/organizations?q={body['name']}&status=active").json()["data"]
    assert found["total"] == 1 and set(found["items"][0]) == REGISTRY
    assert root.get("/platform/organizations?q=%25").json()["data"]["total"] == 0  # % is text, not a wildcard
    r = root.patch(f"/platform/organizations/{org_id}", {"reference": "REG-1"})
    assert r.json()["data"]["reference"] == "REG-1"
    assert root.patch(f"/platform/organizations/{org_id}", {"status": "suspended"}).status_code == 422
    assert root.patch(f"/platform/organizations/{org_id}", {"name": None}).status_code == 422
    # organization users cannot use platform routes; Super Admin cannot use organization routes
    admin = login(app, org.admin)
    assert admin.get("/platform/organizations").status_code == 403
    assert admin.post(f"/platform/organizations/{org_id}/suspend", {"reason": "because"}).status_code == 403
    for path in ("/users", "/roles", "/organization", "/organization/credentials/sandbox", "/organization/deletion",
                 "/organization/recovery-requests"):
        assert root.get(path).status_code == 403, path


def test_organization_profile(app, org, world):
    admin = login(app, org.admin)
    assert admin.get("/organization").json()["data"]["id"] == org.id
    r = admin.patch("/organization", {"contact_phone": "+254 700 000000"})
    assert r.status_code == 200 and r.json()["data"]["contact_phone"] == "+254 700 000000"
    for bad in ({"name": "New"}, {"status": "suspended"}, {"id": 1}, {"contact_email": None}):
        assert admin.patch("/organization", bad).status_code == 422, bad
    assert login(app, org.viewer).get("/organization").status_code == 403


def test_suspension_ends_sessions_and_links_for_good(app, world, root, org, outbox):
    admin = login(app, org.admin)
    token = admin.post(f"/users/{org.viewer.id}/setup-link").json()["data"]["setup_token"]
    assert root.post(f"/platform/organizations/{org.id}/suspend", {"reason": "unpaid"}).status_code == 200
    assert root.post(f"/platform/organizations/{org.id}/suspend", {"reason": "again"}).status_code == 200
    assert admin.get("/auth/me").status_code == 401 and Client(app).login(org.admin.email).status_code == 401
    assert root.post(f"/platform/organizations/{org.id}/reactivate").status_code == 200
    assert admin.get("/auth/me").status_code == 401
    assert Client(app).post("/auth/setup-password", {"token": token, "password": NEW}).status_code == 400
    assert Client(app).login(org.admin.email).status_code == 200


# ------------------------------------------------------------------ credentials and second factor
def test_credentials_are_write_only(app, org, world, root, caplog):
    admin = login(app, org.admin)
    assert admin.get("/organization/credentials/sandbox").status_code == 404
    r = admin.put("/organization/credentials/sandbox", CREDS)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["consumer_key"] == "****1234"
    text = r.text + admin.get("/organization/credentials/sandbox").text + caplog.text
    stored = str(world.sql("SELECT details FROM audit_logs WHERE organization_id = :o", o=org.id).all())
    for secret in ("consumer_key", "consumer_secret", "passkey"):
        assert CREDS[secret] not in text + stored
    assert root.put("/organization/credentials/sandbox", CREDS).status_code == 403
    r = admin.put("/organization/credentials/sandbox", {**CREDS, "shortcode": "abc"})
    assert r.status_code == 422 and "abc" not in r.text
    assert admin.get("/organization/credentials/staging").status_code == 422
    world.sql("UPDATE sessions SET password_confirmed_at = NOW() - INTERVAL 20 MINUTE WHERE user_id = :u", u=org.admin.id)
    assert admin.put("/organization/credentials/sandbox", CREDS).status_code == 403


def test_anyone_who_can_change_credentials_needs_a_second_factor(mfa_app, org, world):
    finance = world.mkuser(org.id, [world.mkrole(org.id, "Finance", ["payments.configure"])])
    c = Client(mfa_app)
    assert c.login(finance.email).json()["data"]["mfa_pending"] is True
    assert c.put("/organization/credentials/sandbox", CREDS).status_code == 403
    assert Client(mfa_app).login(org.viewer.email).json()["data"]["mfa_pending"] is False


def test_custom_roles_cannot_hold_the_delete_permission(app, org):
    r = login(app, org.admin).post("/roles", {"name": "Deleter", "permissions": ["organization.delete"]})
    assert r.status_code == 422


# ------------------------------------------------------------------ recovery
def test_recovery_needs_the_organization_then_approval_then_the_wait(app, world, root, org, outbox):
    other = world.mkuser(org.id, [org.admin_role])
    anon = Client(app)
    for email in (org.admin.email, f"nobody-{world.tag}@example.com", org.viewer.email):
        r = anon.post("/auth/recovery-request", {"email": email})
        assert r.status_code == 202
    assert [m.to for m in outbox.mails] == [org.admin.email]  # same answer, mail only for a Client Admin
    assert root.get("/platform/recovery-requests").json()["data"] == [] or all(
        i["organization_id"] != org.id for i in root.get("/platform/recovery-requests").json()["data"])
    token = outbox.token(org.admin.email, "recovery")
    assert anon.post("/auth/recovery-confirm", {"token": token}).status_code == 200
    assert anon.post("/auth/recovery-confirm", {"token": token}).status_code == 400
    assert outbox.to(other.email)  # the other admins are told
    item = next(i for i in root.get("/platform/recovery-requests").json()["data"] if i["organization_id"] == org.id)
    assert item["email"] == "u***@example.invalid" and "user_id" not in item
    world.sql("INSERT INTO user_mfa (user_id, totp_secret_enc, confirmed_at) VALUES (:u, 'x', NOW())", u=org.admin.id)
    r = root.post(f"/platform/recovery-requests/{item['id']}/approve", {"written_reference": "letter 7"})
    assert r.status_code == 200 and "token" not in r.text
    outbox.mails.clear()
    worker.run_due(app.state.settings, outbox)
    assert not outbox.to(org.admin.email)  # still waiting
    outbox.working = False
    due(app, world, "recovery_requests", "release_at", org.id)
    assert world.sql("SELECT state FROM recovery_requests WHERE id = :i", i=item["id"]).scalar() == "approved"
    outbox.working = True
    worker.run_due(app.state.settings, outbox)
    link = outbox.token(org.admin.email, "setup")
    assert world.sql("SELECT COUNT(*) FROM user_mfa WHERE user_id = :u", u=org.admin.id).scalar() == 1
    assert anon.post("/auth/setup-password", {"token": link, "password": NEW}).status_code == 200
    assert world.sql("SELECT COUNT(*) FROM user_mfa WHERE user_id = :u", u=org.admin.id).scalar() == 0


def test_recovery_can_be_cancelled(app, world, root, org, outbox):
    other = world.mkuser(org.id, [org.admin_role])
    anon = Client(app)
    anon.post("/auth/recovery-request", {"email": org.admin.email})
    anon.post("/auth/recovery-confirm", {"token": outbox.token(org.admin.email, "recovery")})
    c = login(app, other)
    item = c.get("/organization/recovery-requests").json()["data"][0]
    assert c.post(f"/organization/recovery-requests/{item['id']}/cancel").status_code == 200
    r = root.post(f"/platform/recovery-requests/{item['id']}/approve", {"written_reference": "letter"})
    assert r.status_code == 404
    # the owner signing in normally also cancels
    anon.post("/auth/recovery-request", {"email": org.admin.email})
    anon.post("/auth/recovery-confirm", {"token": outbox.token(org.admin.email, "recovery")})
    login(app, org.admin)
    assert c.get("/organization/recovery-requests").json()["data"] == []


def test_the_platform_is_told_when_a_reported_request_is_cancelled(app, world, root, org, outbox, monkeypatch):
    other = world.mkuser(org.id, [org.admin_role])
    anon, c = Client(app), login(app, other)
    support = "support@example.invalid"
    monkeypatch.setattr(app.state.settings, "support_email", support)
    told = lambda: [m for m in outbox.to(support) if m.subject == "A recovery request was cancelled"]

    anon.post("/auth/recovery-request", {"email": org.admin.email})
    login(app, org.admin)
    assert not told()  # never confirmed, so the platform never heard of it

    for cancel in ("sign-in", "button"):
        outbox.mails.clear()
        anon.post("/auth/recovery-request", {"email": org.admin.email})
        anon.post("/auth/recovery-confirm", {"token": outbox.token(org.admin.email, "recovery")})
        if cancel == "sign-in":
            login(app, org.admin)
        else:
            item = c.get("/organization/recovery-requests").json()["data"][0]
            assert c.post(f"/organization/recovery-requests/{item['id']}/cancel").status_code == 200
        assert len(told()) == 1, cancel
    login(app, org.admin)
    assert len(told()) == 1  # already cancelled: no second email


# ------------------------------------------------------------------ deletion
def ask_and_confirm(app, root, org):
    admin = login(app, org.admin)
    assert admin.post("/organization/deletion", {"confirm": "delete org"}).status_code == 201
    request_id = next(i for i in root.get("/platform/deletion-requests").json()["data"]
                      if i["organization_id"] == org.id)["id"]
    r = root.post(f"/platform/deletion-requests/{request_id}/confirm",
                  {"written_reference": "letter 9", "message": "We received your letter and confirm."})
    assert r.status_code == 200, r.text
    return admin, request_id


def test_deletion_rules(app, world, root, org, outbox):
    admin = login(app, org.admin)
    assert admin.post("/organization/deletion", {"confirm": "yes"}).status_code == 422
    everything = [r[0] for r in world.sql("SELECT name FROM permissions WHERE scope = 'organization'")]
    imposter = world.mkuser(org.id, [world.mkrole(org.id, "Everything", everything)])
    assert login(app, imposter).post("/organization/deletion", {"confirm": "delete org"}).status_code == 403
    assert root.post("/organization/deletion", {"confirm": "delete org"}).status_code == 403
    assert admin.delete("/organization/deletion").status_code == 409
    assert admin.post("/organization/deletion", {"confirm": "delete org"}).status_code == 201
    assert admin.post("/organization/deletion", {"confirm": "delete org"}).status_code == 409
    assert admin.delete("/organization/deletion").json()["data"]["result"] == "deletion_cancelled"


def test_confirmed_deletion_waits_an_hour_and_can_be_cancelled(app, world, root, org, outbox):
    other = world.mkuser(org.id, [org.admin_role])
    admin, _ = ask_and_confirm(app, root, org)
    assert any("We received your letter" in m.body for m in outbox.to(other.email))
    worker.run_due(app.state.settings, outbox)
    assert status_of(world, org.id) == "active"
    assert login(app, other).delete("/organization/deletion").status_code == 200
    due(app, world, "deletion_requests", "starts_at", org.id)
    assert status_of(world, org.id) == "active"


def test_restore_within_30_days(app, world, root, org, outbox):
    admin, _ = ask_and_confirm(app, root, org)
    due(app, world, "deletion_requests", "starts_at", org.id)
    assert status_of(world, org.id) == "pending_deletion"
    assert admin.get("/auth/me").status_code == 401 and Client(app).login(org.viewer.email).status_code == 401
    admin = login(app, org.admin)
    assert admin.get("/auth/me").json()["data"]["permissions"] == ["organization.delete"]
    assert admin.get("/users").status_code == 403
    assert admin.get("/organization/recovery-requests").status_code == 200
    assert root.post(f"/platform/organizations/{org.id}/suspend", {"reason": "not allowed"}).status_code == 409
    assert admin.delete("/organization/deletion").json()["data"]["result"] == "restored"
    assert status_of(world, org.id) == "active" and Client(app).login(org.viewer.email).status_code == 200


def test_erase_removes_access_and_secrets_but_keeps_records(app, world, root, org, outbox):
    assert login(app, org.admin).put("/organization/credentials/sandbox", CREDS).status_code == 200
    ask_and_confirm(app, root, org)
    due(app, world, "deletion_requests", "starts_at", org.id)
    due(app, world, "deletion_requests", "erase_after", org.id)
    assert status_of(world, org.id) == "erased"
    assert Client(app).login(org.admin.email).status_code == 401
    assert world.sql("SELECT COUNT(*) FROM organization_credentials WHERE organization_id = :o", o=org.id).scalar() == 0
    users = world.sql("SELECT email, password_hash, name FROM users WHERE organization_id = :o", o=org.id).all()
    assert all(e.startswith("erased-") and h is None and n == "Deleted user" for e, h, n in users)
    assert world.sql("SELECT COUNT(*) FROM audit_logs WHERE organization_id = :o", o=org.id).scalar() > 0
    assert root.patch(f"/platform/organizations/{org.id}", {"reference": "x"}).status_code == 409
    assert root.get(f"/platform/organizations/{org.id}").json()["data"]["setup_complete"] is False


def test_link_page_is_locked_down(app):
    r = Client(app).http.get("/link")
    assert r.status_code == 200 and "script-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["referrer-policy"] == "no-referrer"
    assert Client(app).http.get("/assets/link.js").status_code == 200
