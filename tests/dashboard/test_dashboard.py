"""Phase 9: pages, sessions, payments, export, audit log and password links. No test leaves this computer."""
import secrets
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.db.session import get_engine
from scripts import simulate_payment
from tests.auth.conftest import Client, _fresh_throttle, app, deployment, login, org, world  # noqa: F401
from tests.organizations.conftest import outbox, root  # noqa: F401

ASSETS = Path(__file__).parents[2] / "public" / "assets"


def data(response, status=200):
    assert response.status_code == status, response.text
    return response.json()["data"]


@pytest.mark.parametrize("path", ["/app", "/link"])
def test_pages_send_the_policy_and_contain_nothing_inline(app, path):
    r = Client(app).http.get(path)
    csp = r.headers["content-security-policy"]
    assert r.status_code == 200 and "script-src 'self';" in csp and "form-action 'none'" in csp
    assert "require-trusted-types-for 'script'" in csp and "unsafe" not in csp
    assert "<style" not in r.text and " style=" not in r.text and " onclick=" not in r.text
    assert r.text.count("<script") == 1 and 'src="/assets/' in r.text and "SANDBOX" in r.text


def test_scripts_use_no_html_sinks_or_outside_addresses(app):
    for file in ASSETS.glob("*.js"):
        code = "\n".join(line.split("//")[0] for line in file.read_text(encoding="utf-8").splitlines())
        for banned in (".innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "document.write", "https://"):
            assert banned not in code, (file.name, banned)


def idle(world, user, seconds):
    world.sql("UPDATE sessions SET last_activity = NOW() - INTERVAL :s SECOND WHERE user_id = :u", s=seconds, u=user.id)


def test_asking_the_time_left_does_not_renew_the_session(app, org, world):
    c = login(app, org.admin)
    idle(world, org.admin, 1200)
    first = data(c.get("/auth/session-time"))["seconds_left"]
    assert 590 <= first <= 600 and data(c.get("/auth/session-time"))["seconds_left"] <= first
    data(c.get("/auth/me"))  # a person's request does renew it
    assert data(c.get("/auth/session-time"))["seconds_left"] > 1790
    idle(world, org.admin, 1800)
    assert c.get("/auth/session-time").status_code == 401


def test_super_admin_has_the_shorter_idle_limit(app, root, world):
    assert data(root.get("/auth/session-time"))["seconds_left"] <= 900
    idle(world, root.user, 901)
    assert root.get("/auth/me").status_code == 401


def test_cookie_ends_with_the_browser_and_is_named_per_deployment(app, org):
    c = Client(app)
    r = c.login(org.admin.email)
    cookie = r.headers["set-cookie"].lower()
    assert cookie.startswith("crawpay_sandbox_session=") and "max-age" not in cookie and "samesite=strict" in cookie
    with deployment(app, "production"):
        assert c.http.get("/api/v1/auth/me").status_code == 401


@pytest.fixture
def shop(app, org, world):
    admin = login(app, org.admin)
    made = data(admin.post("/clients", {"name": "Shop " + secrets.token_hex(3), "environment": "sandbox"}), 201)
    with Session(get_engine()) as db:
        ids = []
        for outcome, amount in (("success", 100), ("failed", 40)):
            request_id = simulate_payment.create(db, org.id, made["id"], amount, 0)
            db.commit()
            simulate_payment.settle(db, request_id, outcome)
        db.commit()
    yield admin, made["id"]
    for table in ("webhook_deliveries", "transactions", "stk_requests"):
        world.sql(f"DELETE FROM {table} WHERE organization_id = :o", o=org.id)


def test_payments_are_listed_masked_and_summed(shop):
    admin, client_id = shop
    listed = data(admin.get("/transactions"))
    assert listed["total"] == 2 and all("***" in t["phone"] for t in listed["items"])
    one = listed["items"][0]
    assert data(admin.get(f"/transactions/{one['id']}"))["client_id"] == client_id
    assert data(admin.get("/transactions?status=SUCCESS"))["total"] == 1
    assert data(admin.get(f"/transactions?q={one['merchant_reference']}"))["total"] >= 1
    assert data(admin.get("/transactions?q=nothing"))["total"] == 0
    summary = data(admin.get("/transactions/summary?days=7"))
    assert summary["successful_total"] == 100 and len(summary["daily"]) == 7 and summary["daily"][-1]["total"] == 100


def test_dates_are_nairobi_days(shop, org, world):
    admin, _ = shop
    world.sql("UPDATE transactions SET created_at = '2026-03-04 21:30:00' WHERE organization_id = :o", o=org.id)
    assert data(admin.get("/transactions?date_from=2026-03-05&date_to=2026-03-05"))["total"] == 2
    assert data(admin.get("/transactions?date_to=2026-03-04"))["total"] == 0


def test_another_organization_and_super_admin_see_nothing(app, shop, world, root):
    admin, _ = shop
    payment = data(admin.get("/transactions"))["items"][0]["id"]
    other, role = world.mkorg()
    stranger = login(app, world.mkuser(other, [role]))
    assert data(stranger.get("/transactions"))["total"] == 0
    assert stranger.get(f"/transactions/{payment}").status_code == 404
    for path in ("/transactions", f"/transactions/{payment}", "/transactions/summary", "/transactions/export",
                 "/clients", "/audit-log"):
        assert root.get(path).status_code == 403, path
    assert set(data(root.get("/platform/overview"))) == {"organizations", "waiting"}


def test_export_and_audit_need_their_permissions(app, shop, org, world):
    admin, _ = shop
    viewer = login(app, org.viewer)
    assert viewer.get("/transactions/export").status_code == 403
    assert viewer.get("/audit-log").status_code == 403
    world.sql("UPDATE transactions SET merchant_reference = '=1+1' WHERE organization_id = :o", o=org.id)
    r = admin.get("/transactions/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert "'=1+1" in r.text and "***" in r.text and len(r.text.strip().splitlines()) == 3
    world.sql("UPDATE sessions SET password_confirmed_at = NOW() - INTERVAL 1 HOUR WHERE user_id = :u", u=org.admin.id)
    assert admin.get("/transactions/export").json()["error"]["code"] == "PASSWORD_CONFIRMATION_REQUIRED"
    log = data(admin.get("/audit-log?action=transactions"))
    assert log["total"] == 1 and log["items"][0]["details"] == {"rows": 2}
    assert log["items"][0]["user_email"] == org.admin.email


def test_dashboard_prompt_is_guarded(app, shop, org, world):
    admin, client_id = shop
    body = {"client_id": client_id, "phone": "0712345678", "amount": 5, "reference": "A1"}
    assert login(app, org.viewer).post("/transactions", body).status_code == 403
    r = admin.post("/transactions", body)  # no Idempotency-Key
    assert r.status_code in (400, 503), r.text
    assert admin.post("/transactions", {**body, "client_id": 999999999}).status_code == 404
    data(admin.post(f"/clients/{client_id}/disable"))
    assert admin.post("/transactions", body).json()["error"]["code"] == "CLIENT_DISABLED"


def test_password_link_is_emailed_and_hidden_in_production(app, org, outbox, world):
    admin = login(app, org.admin)
    email = f"new-{secrets.token_hex(4)}@example.com"
    settings = app.state.settings
    app.state.settings = settings.model_copy(update={"app_env": "production"})
    try:
        admin.http.cookies.set("__Host-crawpay_sandbox_session", admin.http.cookies["crawpay_sandbox_session"])
        r = admin.call("POST", "/users", {"name": "New Person", "email": email, "role_ids": []})
    finally:
        app.state.settings = settings
    assert r.status_code == 201 and "setup_token" not in r.text
    assert outbox.token(email, "setup")
    user_id = r.json()["data"]["id"]
    world.users.append(user_id)
    assert admin.patch(f"/users/{user_id}", {"status": "disabled"}).status_code == 200
