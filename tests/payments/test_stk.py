"""Phase 6: STK Push against a fake Daraja. Nothing here reaches Safaricom."""
import base64
import json
import secrets
import threading

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.core.deps import get_encryption_service
from app.services.mpesa import daraja, tokens
from app.services.mpesa.credentials import OrganizationCredentialService
from app.services.organizations import deletion
from app.services.payments import stk
from tests.auth.conftest import _fresh_throttle, app, deployment, login, mfa_app, org, world  # noqa: F401

URL = "/api/v1/merchant/stk/push"
CALLBACK_BASE = "https://pay-test.example.invalid"


class FakeDaraja:
    def __init__(self):
        self.pushes, self.token_calls, self.valid = [], 0, None
        self.answer = None  # a callable(request) that replaces the normal push reply
        self.token_status = 200
        self.lock = threading.Lock()

    def __call__(self, request):
        if request.url.path == daraja.TOKEN_PATH:
            with self.lock:
                self.token_calls += 1
                self.valid = f"token-{self.token_calls}-{secrets.token_hex(4)}"
            if self.token_status != 200:
                return httpx2.Response(self.token_status, json={})
            return httpx2.Response(200, json={"access_token": self.valid, "expires_in": "3599"})
        self.pushes.append((str(request.url), request.headers["authorization"], json.loads(request.content)))
        if self.answer:
            return self.answer(request)
        if request.headers["authorization"] != f"Bearer {self.valid}":
            return httpx2.Response(404, json={"errorCode": "404.001.03", "errorMessage": "Invalid Access Token"})
        return httpx2.Response(200, json={"ResponseCode": "0", "ResponseDescription": "Accepted",
                                          "CheckoutRequestID": "ws_CO_" + secrets.token_hex(10),
                                          "MerchantRequestID": "mr-1"})


def reply(status, **body):
    return lambda request: httpx2.Response(status, json=body)


def raising(exc):
    def answer(request):
        raise exc("boom", request=request)
    return answer


@pytest.fixture
def fake(app):
    fake = FakeDaraja()
    original_client, original_settings = app.state.daraja, app.state.settings
    app.state.daraja = daraja.DarajaClient(transport=httpx2.MockTransport(fake))
    app.state.settings = original_settings.model_copy(update={"mpesa_callback_base_url": CALLBACK_BASE,
                                                              "stk_production_enabled": False})
    yield fake
    app.state.daraja, app.state.settings = original_client, original_settings


class Shop:
    def __init__(self, app, world, org, environment="sandbox"):
        self.app, self.world, self.org = app, world, org
        made = login(app, org.admin).post("/clients", {"name": "Shop " + secrets.token_hex(3),
                                                       "environment": environment})
        assert made.status_code == 201, made.text
        data = made.json()["data"]
        self.id = data["id"]
        token = base64.b64encode(f"{data['api_key_id']}:{data['api_secret']}".encode()).decode()
        self.auth = {"Authorization": "Basic " + token}

    def push(self, key=None, **body):
        payload = {"phone": phone(), "amount": 10, "merchant_reference": "ORD-1", **body}
        headers = dict(self.auth)
        if key != "":
            headers["Idempotency-Key"] = key or secrets.token_hex(12)
        return TestClient(self.app).post(URL, json=payload, headers=headers)

    def read(self, request_id):
        return TestClient(self.app).get(f"/api/v1/merchant/stk/requests/{request_id}", headers=self.auth)


def phone():
    return "07" + str(secrets.randbelow(10**8)).zfill(8)


def save_credentials(world, organization_id, environment="sandbox", kind="CustomerPayBillOnline"):
    from sqlalchemy.orm import Session
    from app.db.session import get_engine
    with Session(get_engine()) as db:
        OrganizationCredentialService(db, get_encryption_service()).save(
            organization_id, environment, "174379", "555555", kind,
            "consumer-key-value", "consumer-secret-value", "passkey-value-123")
        db.commit()


@pytest.fixture
def shop(app, org, world, fake):
    save_credentials(world, org.id)
    yield Shop(app, world, org)
    for table in ("callbacks", "transactions", "stk_requests", "daraja_tokens"):
        world.sql(f"DELETE FROM {table} WHERE organization_id = :o", o=org.id)


def rows(world, shop):
    return world.sql("SELECT s.*, t.status AS tx, t.result_description AS why FROM stk_requests s"
                     " JOIN transactions t ON t.stk_request_id = s.id WHERE s.organization_id = :o ORDER BY s.id",
                     o=shop.org.id).mappings().all()


def code(r):
    return r.json()["error"]["code"]


# ------------------------------------------------------------------ the happy path
def test_accepted_push_stores_both_rows_and_sends_the_right_fields(shop, world, fake):
    r = shop.push(phone="+254 712 345 678", amount=25, account_reference="INV7")
    assert r.status_code == 202, r.text
    data = r.json()["data"]
    assert (data["status"], data["transaction_status"], data["amount"]) == ("ACCEPTED", "PENDING", 25)
    assert data["phone"] == "254712***678" and data["checkout_request_id"].startswith("ws_CO_")
    row = rows(world, shop)[0]
    assert (row["status"], row["tx"], row["phone"]) == ("ACCEPTED", "PENDING", "254712345678")
    url, _, sent = fake.pushes[0]
    assert url.startswith("https://sandbox.safaricom.co.ke/")
    assert (sent["BusinessShortCode"], sent["PartyB"], sent["PartyA"], sent["Amount"]) == (
        "174379", "174379", "254712345678", 25)
    stamp = sent["Timestamp"]
    assert base64.b64decode(sent["Password"]).decode() == "174379passkey-value-123" + stamp and len(stamp) == 14
    # the token in the callback URL is stored only as a hash
    assert sent["CallBackURL"].startswith(CALLBACK_BASE + "/api/v1/callbacks/stk/")
    raw = sent["CallBackURL"].rsplit("/", 1)[1]
    import hashlib
    assert row["callback_token"] == hashlib.sha256(raw.encode()).hexdigest() != raw
    assert shop.read(data["id"]).json()["data"]["status"] == "ACCEPTED"


def test_buy_goods_sends_the_till_as_party_b(shop, world, fake):
    save_credentials(world, shop.org.id, kind="CustomerBuyGoodsOnline")
    assert shop.push().status_code == 202
    sent = fake.pushes[0][2]
    assert (sent["BusinessShortCode"], sent["PartyB"], sent["TransactionType"]) == (
        "174379", "555555", "CustomerBuyGoodsOnline")


# ------------------------------------------------------------------ outcomes
@pytest.mark.parametrize("answer, expected_code", [
    (reply(400, errorCode="400.002.02", errorMessage="Bad Request - Invalid PhoneNumber"), "STK_PUSH_FAILED"),
    (reply(500, errorCode="500.001.1001", errorMessage="Wrong credentials"), "STK_PUSH_FAILED"),
    (reply(500, errorCode="500.001.1001", errorMessage="Unable to lock subscriber, a transaction is in process"),
     "CUSTOMER_BUSY"),
    (reply(200, ResponseCode="1", ResponseDescription="Rejected"), "STK_PUSH_FAILED"),
    (raising(httpx2.ConnectError), "STK_PUSH_FAILED"),
    (raising(httpx2.ConnectTimeout), "STK_PUSH_FAILED"),
    (raising(httpx2.PoolTimeout), "STK_PUSH_FAILED"),
])
def test_clear_failures_mark_both_rows_failed(shop, world, fake, answer, expected_code):
    fake.answer = answer
    r = shop.push()
    assert r.status_code == 502 and code(r) == expected_code, r.text
    row = rows(world, shop)[0]
    assert (row["status"], row["tx"]) == ("FAILED", "FAILED") and row["why"]
    assert row["response_code"] in (None, "400.002.02", "500.001.1001", "1")
    assert len(fake.pushes) == 1


@pytest.mark.parametrize("answer", [
    raising(httpx2.ReadTimeout), raising(httpx2.WriteError), raising(httpx2.RemoteProtocolError),
    raising(RuntimeError),
    reply(500, errorCode="500.001.1001", errorMessage="Internal server error"),
    reply(503, errorCode="500.003.02", errorMessage="Spike arrest violation"),
    reply(504), reply(403), reply(200, ResponseCode="0"), reply(200),
    lambda request: httpx2.Response(200, text="<html>"),
    lambda request: httpx2.Response(302, headers={"Location": "https://elsewhere.example"}),
])
def test_anything_unclear_is_unknown_and_stays_pending_and_is_not_retried(shop, world, fake, answer):
    fake.answer = answer
    r = shop.push()
    assert r.status_code == 202 and r.json()["data"]["status"] == "UNKNOWN", r.text
    assert (rows(world, shop)[0]["status"], rows(world, shop)[0]["tx"]) == ("UNKNOWN", "PENDING")
    assert len(fake.pushes) == 1


# ------------------------------------------------------------------ tokens
def test_token_is_shared_encrypted_and_replaced_once_when_rejected(shop, world, fake):
    assert shop.push().status_code == 202 and shop.push().status_code == 202
    assert fake.token_calls == 1
    stored = world.sql("SELECT token_enc FROM daraja_tokens WHERE organization_id = :o", o=shop.org.id).scalar()
    assert stored.startswith("v1:") and "token-" not in stored
    fake.valid = "cancelled-by-another-system"
    assert shop.push().json()["data"]["status"] == "ACCEPTED"
    assert fake.token_calls == 2 and len(fake.pushes) == 4


def test_a_token_rejected_twice_fails(shop, world, fake):
    fake.answer = reply(404, errorCode="404.001.03", errorMessage="Invalid Access Token")
    assert shop.push().status_code == 502
    assert len(fake.pushes) == 2 and rows(world, shop)[0]["status"] == "FAILED"


def test_bad_consumer_key_fails_without_sending(shop, world, fake):
    fake.token_status = 400
    r = shop.push()
    assert r.status_code == 502 and "consumer key" in r.json()["data"]["reason"]
    assert fake.pushes == []


def test_saving_new_credentials_drops_the_token(shop, world, fake):
    shop.push()
    save_credentials(world, shop.org.id)
    shop.push()
    assert fake.token_calls == 2


def test_workers_refreshing_together_fetch_one_token(shop, world, fake):
    client, found = shop.app.state.daraja, []
    barrier = threading.Barrier(6)

    def work():
        barrier.wait()
        found.append(tokens.get_token(client, get_encryption_service(), shop.org.id, "sandbox"))

    threads = [threading.Thread(target=work) for _ in range(6)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert len(found) == 6 and len(set(found)) == 1 and fake.token_calls == 1


# ------------------------------------------------------------------ idempotency
def test_replay_returns_the_same_record_without_a_second_prompt(shop, world, fake):
    number, key = phone(), "order-0001-try"
    first, again = shop.push(key, phone=number), shop.push(key, phone=number)
    assert first.status_code == again.status_code == 202
    assert first.json()["data"]["id"] == again.json()["data"]["id"] and len(fake.pushes) == 1
    r = shop.push(key, phone=number, amount=11)
    assert r.status_code == 422 and code(r) == "IDEMPOTENCY_KEY_REUSED"
    # case matters, so this is a new key and only the phone limit stops it
    assert code(shop.push(key.upper(), phone=number)) == "PHONE_BUSY"
    assert len(rows(world, shop)) == 1


def test_a_failed_request_replays_as_failed(shop, fake):
    number = phone()
    fake.answer = reply(400, errorCode="400.002.02", errorMessage="Bad Request")
    assert shop.push("failed-key-1", phone=number).status_code == 502
    assert shop.push("failed-key-1", phone=number).status_code == 502
    fake.answer = None
    assert shop.push("failed-key-2", phone=number).status_code == 202  # a failure frees the phone


def test_key_is_required_and_checked(shop):
    for key in ("", "short", "has space 123", "x" * 101):
        r = shop.push(key)
        assert r.status_code == 400 and code(r) == "IDEMPOTENCY_KEY_REQUIRED", key


def test_concurrent_calls_with_one_key_send_one_prompt(shop, world, fake):
    number, results = phone(), []
    barrier = threading.Barrier(5)

    def work():
        barrier.wait()
        results.append(shop.push("same-key-123", phone=number).status_code)

    threads = [threading.Thread(target=work) for _ in range(5)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert len(results) == 5 and set(results) <= {202, 409}
    assert len(fake.pushes) == 1 and len(rows(world, shop)) == 1


def test_in_progress_then_stale(shop, world, fake):
    number = phone()
    shop.push("stuck-key-1", phone=number)
    world.sql("UPDATE stk_requests SET status = 'INITIATED' WHERE organization_id = :o", o=shop.org.id)
    r = shop.push("stuck-key-1", phone=number)
    assert r.status_code == 409 and r.headers["retry-after"] == "5"
    world.sql("UPDATE stk_requests SET created_at = NOW() - INTERVAL 121 SECOND WHERE organization_id = :o",
              o=shop.org.id)
    assert shop.push("stuck-key-1", phone=number).json()["data"]["status"] == "UNKNOWN"


# ------------------------------------------------------------------ limits, validation, access
def test_client_rate_limit(shop, monkeypatch):
    monkeypatch.setattr(stk, "PER_CLIENT_PER_MINUTE", 2)
    assert shop.push().status_code == 202 and shop.push().status_code == 202
    r = shop.push()
    assert r.status_code == 429 and code(r) == "RATE_LIMITED"


def test_validation_writes_nothing(shop, world, fake):
    for bad in ({"amount": 0}, {"amount": 250001}, {"amount": 1.5}, {"amount": "10"}, {"phone": "0812345678"},
                {"phone": "12345"}, {"merchant_reference": ""}, {"account_reference": "has space"},
                {"account_reference": "x" * 13}, {"description": "x" * 14}, {"organization_id": 1},
                {"callback_url": "https://evil.example"}, {"environment": "production"}):
        assert shop.push(**bad).status_code == 422, bad
    assert fake.pushes == [] and rows(world, shop) == []


def test_needs_merchant_credentials(app, fake):
    r = TestClient(app).post(URL, json={"phone": "0712345678", "amount": 1, "merchant_reference": "a"})
    assert r.status_code == 401


def test_missing_daraja_credentials(app, org, world, fake):
    shop = Shop(app, world, org)
    r = shop.push()
    assert r.status_code == 409 and code(r) == "CREDENTIALS_NOT_CONFIGURED" and fake.pushes == []


def test_one_organization_cannot_read_or_use_anothers(shop, app, world, fake):
    made = shop.push().json()["data"]
    other_org = _another_org(world)
    other = Shop(app, world, other_org)
    assert other.read(made["id"]).status_code == 404
    assert code(other.push()) == "CREDENTIALS_NOT_CONFIGURED"
    second_client = Shop(app, world, shop.org)
    assert second_client.read(made["id"]).status_code == 404


def _another_org(world):
    from types import SimpleNamespace
    org_id, role = world.mkorg()
    return SimpleNamespace(id=org_id, admin=world.mkuser(org_id, [role]))


def test_disabled_client_is_refused(shop, fake):
    login(shop.app, shop.org.admin).post(f"/clients/{shop.id}/disable")
    r = shop.push()
    assert r.status_code == 403 and code(r) == "CLIENT_DISABLED" and fake.pushes == []


def test_production_is_off_by_default(app, org, world, fake):
    save_credentials(world, org.id, "production")
    with deployment(app, "production"):
        shop = Shop(app, world, org, "production")
        r = shop.push()
        assert r.status_code == 403 and code(r) == "PRODUCTION_PAYMENTS_DISABLED" and fake.pushes == []
        app.state.settings = app.state.settings.model_copy(update={"stk_production_enabled": True})
        assert shop.push().status_code == 202
        assert fake.pushes[0][0].startswith("https://api.safaricom.co.ke/")
    for table in ("transactions", "stk_requests", "daraja_tokens"):
        world.sql(f"DELETE FROM {table} WHERE organization_id = :o", o=org.id)


@pytest.mark.parametrize("base", ["", "http://pay.example.invalid", "https://mpesa.example.invalid",
                                  "https://x.example.invalid/query", "https://user@x.example.invalid"])
def test_unusable_callback_address_sends_nothing(shop, world, fake, base):
    shop.app.state.settings = shop.app.state.settings.model_copy(update={"mpesa_callback_base_url": base})
    r = shop.push()
    assert r.status_code == 503 and fake.pushes == [] and rows(world, shop) == []


def test_busy_server_writes_nothing(shop, world, fake):
    shop.app.state.daraja = daraja.DarajaClient(1, transport=httpx2.MockTransport(fake))
    shop.app.state.daraja.slots.acquire()
    r = shop.push()
    assert r.status_code == 503 and code(r) == "BUSY" and rows(world, shop) == []


def test_logs_hold_no_secrets_or_phone_numbers(shop, fake, caplog):
    caplog.set_level("DEBUG")
    number = "0712345999"
    shop.push(phone=number)
    fake.answer = reply(500, errorCode="500.001.1001", errorMessage=f"Wrong credentials for {number}")
    shop.push()
    url, bearer, sent = fake.pushes[0]
    for secret in ("consumer-secret-value", "passkey-value-123", sent["Password"], bearer.split()[1],
                   sent["CallBackURL"].rsplit("/", 1)[1], number, "254712345999"):
        assert secret not in caplog.text, secret


def test_erasing_an_organization_keeps_payments_and_drops_tokens(shop, world, fake):
    shop.push()
    from sqlalchemy.orm import Session
    from app.db.session import get_engine
    with Session(get_engine()) as db:
        deletion.erase(db, shop.org.id)
        db.commit()
    assert len(rows(world, shop)) == 1
    assert world.sql("SELECT COUNT(*) FROM daraja_tokens WHERE organization_id = :o", o=shop.org.id).scalar() == 0
    assert shop.push().status_code == 401  # the merchant secret is erased too
