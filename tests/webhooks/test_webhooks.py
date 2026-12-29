"""Phase 8: merchant webhooks. No test leaves this computer."""
import asyncio
import json
import secrets
import threading
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer

import httpx2
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session
from standardwebhooks import Webhook

from app.core.deps import get_encryption_service
from app.db.session import get_engine
from app.services.organizations import deletion
from app.services.payments import results
from app.services.webhooks import addresses, delivery, sender, signing
from scripts import simulate_payment, webhook_receiver
from tests.auth.conftest import _fresh_throttle, app, deployment, login, mfa_app, org, world  # noqa: F401
from tests.organizations.conftest import Outbox, root  # noqa: F401

URL = "https://shop.example.com/hooks/pay"
PUBLIC = "93.184.216.34"


def public(host, port):
    return [PUBLIC]


@pytest.fixture(autouse=True)
def _no_real_dns(monkeypatch):
    monkeypatch.setattr(addresses, "_getaddrinfo", public)


class Merchant:
    """The merchant's server."""

    def __init__(self):
        self.requests, self.status, self.error = [], 200, None

    def __call__(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error("boom", request=request)
        return httpx2.Response(self.status, headers={"location": "https://elsewhere.example/"})


class Hook:
    def __init__(self, app, world, org):
        self.app, self.world, self.org, self.merchant, self.mail = app, world, org, Merchant(), Outbox()
        self.admin = login(app, org.admin)
        made = self.admin.post("/clients", {"name": "Shop " + secrets.token_hex(3), "environment": "sandbox"})
        assert made.status_code == 201, made.text
        data = made.json()["data"]
        self.client_id, self.key = data["id"], (data["api_key_id"], data["api_secret"])
        self.base = f"/clients/{self.client_id}/webhook"
        saved = self.admin.put(self.base, {"url": URL})
        assert saved.status_code == 200, saved.text
        self.secret = saved.json()["data"]["signing_secret"]

    def pay(self, outcome="success", age=0):
        with Session(get_engine()) as db:
            request_id = simulate_payment.create(db, self.org.id, self.client_id, 25, age)
            db.commit()
            simulate_payment.settle(db, request_id, outcome)
        return request_id

    def work(self):
        with Session(get_engine()) as db:
            return delivery.run_due(db, self.app.state.settings, get_encryption_service(), self.mail,
                                    transport=httpx2.MockTransport(self.merchant))

    def due(self):
        self.world.sql("UPDATE webhook_deliveries SET next_attempt_at = NOW() WHERE organization_id = :o"
                       " AND status IN ('PENDING', 'FAILED')", o=self.org.id)

    def rows(self):
        return [dict(r) for r in self.world.sql(
            "SELECT * FROM webhook_deliveries WHERE client_id = :c ORDER BY id", c=self.client_id).mappings()]

    def verify(self, request, secret=None):
        return Webhook(secret or self.secret).verify(request.content, dict(request.headers))


@pytest.fixture
def hook(app, org, world):
    # Only this test's deliveries may be due.
    world.sql("UPDATE webhook_deliveries SET next_attempt_at = NOW() + INTERVAL 1 DAY"
              " WHERE status IN ('PENDING', 'FAILED')")
    yield Hook(app, world, org)
    for table in ("webhook_deliveries", "merchant_webhooks", "transactions", "stk_requests"):
        world.sql(f"DELETE FROM {table} WHERE organization_id = :o", o=org.id)


# ------------------------------------------------------------------ signing and sending
def test_signed_delivery_passes_the_official_library(hook):
    hook.pay()
    assert hook.work() == 1
    request = hook.merchant.requests[0]
    event = hook.verify(request)
    assert event["type"] == "payment.succeeded"
    data = event["data"]
    assert (data["status"], data["reason"], data["amount"], data["phone"], data["environment"]) == (
        "SUCCESS", "PAID", 25, "254700***000", "sandbox")
    assert data["receipt_number"].startswith("SIM") and data["merchant_reference"].startswith("SIM-")
    # connected to the checked address, but the certificate and Host are for the name
    assert request.url.host == PUBLIC and request.headers["host"] == "shop.example.com"
    assert request.extensions["sni_hostname"] == "shop.example.com" and request.url.path == "/hooks/pay"
    row = hook.rows()[0]
    assert (row["status"], row["attempts"], row["event_id"]) == ("DELIVERED", 1, request.headers["webhook-id"])
    assert hook.work() == 0
    with pytest.raises(Exception):
        hook.verify(request, signing.new_secret())


def test_one_event_per_payment_and_a_late_success_follows_a_timeout(hook):
    first = hook.pay("failed")
    with Session(get_engine()) as db:  # the same result arriving again changes nothing
        results.apply_failure(db, results.lock(db, first), 1, "again")
        db.commit()
    assert [r["event"] for r in hook.rows()] == ["payment.failed"]
    hook.pay("late", age=results.NO_RESPONSE_AFTER + 1)
    assert [r["event"] for r in hook.rows()][1:] == ["payment.failed", "payment.succeeded"]


def test_delivery_row_is_part_of_the_payment_transaction(hook):
    with Session(get_engine()) as db:
        request_id = simulate_payment.create(db, hook.org.id, hook.client_id, 10, 0)
        db.commit()
        results.apply_failure(db, results.lock(db, request_id), 1032, "cancelled")
        db.rollback()
    assert hook.rows() == []


def test_no_row_without_an_active_webhook(hook):
    assert hook.admin.post(hook.base + "/disable").status_code == 200
    hook.pay()
    assert hook.rows() == []


# ------------------------------------------------------------------ retries
def test_retries_follow_the_schedule_then_give_up_and_email_once(hook):
    hook.merchant.status = 500
    hook.pay()
    waits = []
    for attempt in range(1, delivery.MAX_ATTEMPTS + 1):
        hook.due()
        assert hook.work() == 1
        row = hook.rows()[0]
        assert (row["attempts"], row["last_http_status"]) == (attempt, 500)
        if row["next_attempt_at"]:
            waits.append(hook.world.sql("SELECT TIMESTAMPDIFF(SECOND, NOW(), :t)", t=row["next_attempt_at"]).scalar())
    assert row["status"] == "EXHAUSTED" and len(waits) == 7
    for actual, planned in zip(waits, delivery.DELAYS):
        assert planned - 3 <= actual <= planned * 1.1 + 1
    assert len({r.headers["webhook-id"] for r in hook.merchant.requests}) == 1
    mails = hook.mail.to(hook.org.admin.email)
    assert len(mails) == 1 and "shop.example.com" in mails[0].body and "/hooks/pay" not in mails[0].body
    # a second failure within a day is not emailed
    hook.pay()
    hook.world.sql("UPDATE webhook_deliveries SET attempts = 7 WHERE client_id = :c AND status = 'PENDING'",
                   c=hook.client_id)
    hook.work()
    assert len(hook.mail.to(hook.org.admin.email)) == 1


@pytest.mark.parametrize("status,error,result", [
    (302, None, "redirect"), (404, None, "http_error"), (None, httpx2.ReadTimeout, "timed_out"),
    (None, httpx2.ConnectError, "connection_failed")])
def test_anything_but_2xx_is_retried_and_redirects_are_not_followed(hook, status, error, result):
    hook.merchant.status, hook.merchant.error = status, error
    hook.pay()
    hook.work()
    assert hook.rows()[0]["status"] == "FAILED" and len(hook.merchant.requests) == 1
    history = hook.admin.get(f"{hook.base}/deliveries/{hook.rows()[0]['id']}").json()["data"]["history"]
    assert history[0]["result"] == result


def test_410_turns_the_webhook_off(hook):
    hook.merchant.status = 410
    hook.pay()
    hook.pay("failed")
    hook.work()
    assert {r["status"] for r in hook.rows()} == {"EXHAUSTED"}
    view = hook.admin.get(hook.base).json()["data"]
    assert (view["is_active"], view["disabled_reason"]) == (False, "gone")
    assert hook.mail.to(hook.org.admin.email)


def test_a_claimed_row_is_not_sent_twice_and_comes_back_if_the_worker_dies(hook):
    hook.pay()
    row = hook.rows()[0]
    with Session(get_engine()) as db:
        job = delivery._claim(db, hook.app.state.settings, get_encryption_service(), row["id"])
    assert job and hook.work() == 0
    hook.due()  # the lease has run out
    assert hook.work() == 1 and hook.rows()[0]["status"] == "DELIVERED"


def test_an_address_that_turns_private_is_not_contacted(hook, monkeypatch):
    hook.pay()
    monkeypatch.setattr(addresses, "_getaddrinfo", lambda h, p: [PUBLIC, "10.0.0.5"])
    hook.work()
    assert hook.merchant.requests == [] and hook.rows()[0]["last_error"] == "address_not_allowed"


# ------------------------------------------------------------------ settings, secrets, history
def test_url_rules_on_save(hook, monkeypatch):
    for bad in ("http://shop.example.com/h", "https://127.0.0.1/h", "https://shop.example.com:8443/h",
                "https://u:p@shop.example.com/h", "http://127.0.0.1:9000/webhook", "https://localhost/h"):
        r = hook.admin.put(hook.base, {"url": bad})
        assert r.status_code == 422, bad
    monkeypatch.setattr(addresses, "_getaddrinfo", lambda h, p: ["169.254.169.254"])
    assert hook.admin.put(hook.base, {"url": URL}).status_code == 422


def test_secret_is_shown_once_and_stored_encrypted(hook):
    assert "signing_secret" not in hook.admin.put(hook.base, {"url": URL + "2"}).json()["data"]
    assert "secret_enc" not in hook.admin.get(hook.base).text
    stored = hook.world.sql("SELECT signing_secret_enc FROM merchant_webhooks WHERE client_id = :c",
                            c=hook.client_id).scalar()
    assert hook.secret not in stored and hook.secret[6:] not in stored


def test_rotation_signs_with_both_until_the_old_one_is_revoked(hook):
    new = hook.admin.post(hook.base + "/rotate-secret", {"keep_old_secret": True}).json()["data"]["signing_secret"]
    hook.pay()
    hook.work()
    hook.verify(hook.merchant.requests[-1], new)
    hook.verify(hook.merchant.requests[-1], hook.secret)
    assert hook.admin.post(hook.base + "/revoke-old-secret").status_code == 200
    hook.pay()
    hook.work()
    hook.verify(hook.merchant.requests[-1], new)
    with pytest.raises(Exception):
        hook.verify(hook.merchant.requests[-1], hook.secret)


def test_test_event_resend_and_merchant_history(hook):
    assert hook.admin.post(hook.base + "/test").status_code == 202
    hook.work()
    assert hook.verify(hook.merchant.requests[0])["type"] == "webhook.test"
    row = hook.rows()[0]
    assert row["transaction_id"] is None
    assert hook.admin.post(f"{hook.base}/deliveries/{row['id']}/resend").status_code == 202
    assert hook.admin.post(f"{hook.base}/deliveries/{row['id']}/resend").status_code == 409
    hook.work()
    first, second = hook.merchant.requests
    assert first.content == second.content and first.headers["webhook-id"] == second.headers["webhook-id"]
    api = TestClient(hook.app)
    listed = api.get("/api/v1/merchant/webhook/deliveries", auth=hook.key).json()["data"]
    assert listed["total"] == 1
    assert len(api.get(f"/api/v1/merchant/webhook/deliveries/{row['id']}", auth=hook.key).json()["data"]["history"]) == 2
    assert api.put("/api/v1/merchant/webhook", auth=hook.key, json={"url": URL}).status_code in (404, 405)


def test_test_events_are_limited(hook):
    for _ in range(5):
        assert hook.admin.post(hook.base + "/test").status_code == 202
    assert hook.admin.post(hook.base + "/test").status_code == 429


def test_nobody_else_can_see_or_change_them(hook, world, root):  # noqa: F811
    hook.pay()
    row = hook.rows()[0]
    other_org, role = world.mkorg()
    other = login(hook.app, world.mkuser(other_org, [role]))
    for client in (other, root):
        refused = {client.get(hook.base).status_code, client.get(hook.base + "/deliveries").status_code,
                   client.get(f"{hook.base}/deliveries/{row['id']}").status_code,
                   client.put(hook.base, {"url": URL}).status_code,
                   client.post(f"{hook.base}/deliveries/{row['id']}/resend").status_code,
                   client.post(hook.base + "/test").status_code}
        assert refused <= {403, 404}, refused
    assert login(hook.app, hook.org.viewer).get(hook.base).status_code == 403


def test_live_deployment_does_not_touch_a_sandbox_endpoint(hook):
    hook.pay()
    with deployment(hook.app, "production"):
        assert hook.admin.put(hook.base, {"url": URL}).status_code in (401, 403, 409)
        hook.work()
    assert hook.merchant.requests == []


def test_changes_need_the_authenticator_when_it_is_required(mfa_app, world):
    org_id, _ = world.mkorg()
    role = world.mkrole(org_id, "Editor", ["clients.view", "clients.update"])
    client = login(mfa_app, world.mkuser(org_id, [role]))
    r = client.put("/clients/1/webhook", {"url": URL})
    assert r.status_code == 403 and r.json()["error"]["code"] == "MFA_REQUIRED"


def test_erasing_an_organization_ends_its_deliveries(hook):
    hook.pay()
    with Session(get_engine()) as db:
        deletion.erase(db, hook.org.id)
        db.commit()
    assert hook.rows()[0]["status"] == "EXHAUSTED" and hook.work() == 0
    stored = hook.world.sql("SELECT url, signing_secret_enc, is_active FROM merchant_webhooks WHERE client_id = :c",
                            c=hook.client_id).one()
    assert tuple(stored) == ("erased", "erased", 0)


# ------------------------------------------------------------------ addresses and settings
@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0",
    "168.63.129.16", "192.88.99.1", "224.0.0.1", "255.255.255.255", "::1", "::", "fe80::1", "fc00::1",
    "fec0::1", "ff02::1", "::ffff:127.0.0.1", "::ffff:93.184.216.34", "64:ff9b::7f00:1", "64:ff9b:1::1",
    "2002:7f00:1::", "2001:db8::1", "not-an-address"])
def test_refused_addresses(address):
    assert not addresses.is_public(address)


def test_public_addresses_and_url_spellings(app):
    assert addresses.is_public(PUBLIC) and addresses.is_public("2606:4700:4700::1111")
    for bad in ("https://2130706433/", "https://0x7f.0.0.1/", "https://127.1/", "https://[::1]/",
                "https://shop.example.com/a b", "https://shop.example.com/#x", "https://intranet/",
                "https://testserver.example\\@evil.com/", "ftp://shop.example.com/"):
        with pytest.raises(addresses.AddressError):
            addresses.parse(bad, app.state.settings)


def test_loopback_setting_cannot_be_on_outside_sandbox_development(make_settings):
    assert make_settings(webhook_allow_loopback=True).webhook_allow_loopback
    with pytest.raises(ValidationError):
        make_settings(webhook_allow_loopback=True, payment_environment="production")
    with pytest.raises(ValidationError):
        make_settings(webhook_allow_loopback=True, app_env="production")


def test_real_socket_to_the_local_receiver(make_settings, monkeypatch, capsys):
    """The whole road once over a real connection: the receiver script verifies what the sender sends."""
    secret = signing.new_secret()
    made = []

    class Capture(ThreadingHTTPServer):
        def __init__(self, address, handler):
            super().__init__(("127.0.0.1", 0), handler)
            made.append(self)

    monkeypatch.setattr(webhook_receiver, "ThreadingHTTPServer", Capture)
    monkeypatch.setattr("sys.argv", ["webhook_receiver", secret])
    thread = threading.Thread(target=webhook_receiver.main, daemon=True)
    thread.start()
    for _ in range(100):
        if made:
            break
        thread.join(0.02)
    url = f"http://127.0.0.1:{made[0].server_address[1]}/webhook"
    body = json.dumps({"at": datetime.now(timezone.utc).isoformat()}).encode()
    stamp = int(datetime.now(timezone.utc).timestamp())
    settings = make_settings(webhook_allow_loopback=True)
    try:
        good = asyncio.run(sender.send(url, body, signing.headers([secret], "msg_1", stamp, body), settings))
        bad = asyncio.run(sender.send(url, body, signing.headers([signing.new_secret()], "msg_2", stamp, body),
                                      settings))
    finally:
        made[0].shutdown()
    assert (good.result, bad.result, bad.status) == ("delivered", "http_error", 401)


def test_an_unreadable_secret_sends_nothing(hook):
    hook.pay()
    hook.world.sql("UPDATE merchant_webhooks SET signing_secret_enc = 'v1:AAAA' WHERE client_id = :c",
                   c=hook.client_id)
    hook.work()
    assert hook.merchant.requests == [] and hook.rows()[0]["last_error"] == "secret_unavailable"
