"""Phase 7: callbacks, STK Query, separation of the two environments and live account requests."""
import json
import secrets

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.deps import get_encryption_service
from app.db.session import get_engine
from app.services import deployment as identity
from app.services.mpesa import daraja
from app.services.payments import callbacks, reconcile, results
from tests.auth.conftest import Client, _fresh_throttle, app, deployment, login, mfa_app, org, world  # noqa: F401
from tests.organizations.conftest import root  # noqa: F401
from tests.payments.test_stk import FakeDaraja, Shop, fake, phone, rows, save_credentials, shop  # noqa: F401


class Query(FakeDaraja):
    """The Phase 6 fake, plus STK Query."""

    def __init__(self):
        super().__init__()
        self.queries, self.verdict = [], None

    def __call__(self, request):
        if request.url.path != daraja.QUERY_PATH:
            return super().__call__(request)
        self.queries.append(json.loads(request.content))
        status, body = self.verdict or (500, {"errorCode": "500.001.1001", "errorMessage": "being processed"})
        return httpx2.Response(status, json=body)

    def result(self, code):
        self.verdict = (200, {"ResponseCode": "0", "ResultCode": str(code), "ResultDesc": f"text {code}"})


@pytest.fixture
def q(app, shop, fake):
    q = Query()
    app.state.daraja = daraja.DarajaClient(transport=httpx2.MockTransport(q))
    return q


class Payment:
    def __init__(self, shop, world, q, amount=10):
        r = shop.push(amount=amount)
        assert r.status_code == 202, r.text
        self.shop, self.world, self.q, self.id = shop, world, q, r.json()["data"]["id"]
        self.checkout = r.json()["data"]["checkout_request_id"]
        self.token = q.pushes[-1][2]["CallBackURL"].rsplit("/", 1)[1]

    def body(self, code, amount=10, receipt=None, checkout=None):
        data = {"MerchantRequestID": "mr", "CheckoutRequestID": checkout or self.checkout, "ResultCode": code,
                "ResultDesc": f"callback {code}"}
        if code == 0:
            data["CallbackMetadata"] = {"Item": [
                {"Name": "Amount", "Value": amount},
                {"Name": "MpesaReceiptNumber", "Value": receipt or "R" + secrets.token_hex(5).upper()},
                {"Name": "TransactionDate", "Value": 20261228150000},
                {"Name": "PhoneNumber", "Value": "2547****000"}]}
        return {"Body": {"stkCallback": data}}

    def callback(self, code, token=None, app=None, **kw):
        r = TestClient(app or self.shop.app).post(f"/api/v1/callbacks/stk/{token or self.token}",
                                                  json=self.body(code, **kw))
        assert r.status_code == 200 and r.json() == {"ResultCode": 0, "ResultDesc": "Accepted"}

    def age(self, seconds):
        self.world.sql("UPDATE stk_requests SET created_at = NOW() - INTERVAL :s SECOND WHERE id = :i",
                       s=seconds, i=self.id)

    def work(self):
        """One worker pass with this payment due."""
        self.world.sql("UPDATE stk_requests SET next_query_at = NOW() WHERE id = :i AND next_query_at IS NOT NULL",
                       i=self.id)
        with Session(get_engine()) as db:
            reconcile.run_due(db, self.shop.app.state.settings, self.shop.app.state.daraja,
                              get_encryption_service(), limit=1000)

    def row(self):
        return dict(self.world.sql(
            "SELECT t.status, t.outcome_reason AS reason, t.receipt_number AS receipt, t.result_code AS code,"
            " s.next_query_at AS next, s.status AS push FROM stk_requests s JOIN transactions t"
            " ON t.stk_request_id = s.id WHERE s.id = :i", i=self.id).mappings().one())

    def state(self):
        row = self.row()
        return row["status"], row["reason"]


@pytest.fixture
def pay(shop, world, q):
    # Only this test's rows may be due: your own sandbox payments are set aside, then put back.
    others = world.sql("SELECT id, next_query_at FROM stk_requests WHERE next_query_at IS NOT NULL").all()
    world.sql("UPDATE stk_requests SET next_query_at = NULL")
    yield Payment(shop, world, q)
    for request_id, due in others:
        world.sql("UPDATE stk_requests SET next_query_at = :d WHERE id = :i", d=due, i=request_id)


# ------------------------------------------------------------------ success needs the query
def test_success_is_recorded_only_after_the_query_confirms(pay, q):
    pay.callback(0, receipt="ABC123XYZ0")
    assert pay.state() == ("PENDING", None) and pay.row()["receipt"] is None
    pay.work()  # "still processing"
    assert pay.state()[0] == "PENDING"
    q.result(0)
    pay.work()
    row = pay.row()
    assert (row["status"], row["reason"], row["receipt"], row["next"]) == ("SUCCESS", "PAID", "ABC123XYZ0", None)
    assert q.queries[-1]["CheckoutRequestID"] == pay.checkout
    data = pay.shop.read(pay.id).json()["data"]
    assert (data["transaction_status"], data["outcome_reason"], data["receipt_number"]) == (
        "SUCCESS", "PAID", "ABC123XYZ0")


def test_a_forged_success_is_overruled_by_the_query(pay, q):
    pay.callback(0)
    q.result(1032)
    pay.work()
    assert pay.state() == ("CANCELLED", "CANCELLED_BY_CUSTOMER") and pay.row()["receipt"] is None


def test_query_success_without_a_callback_and_the_receipt_arrives_later(pay, q):
    q.result(0)
    pay.work()
    assert pay.state() == ("SUCCESS", "PAID") and pay.row()["receipt"] is None
    pay.callback(0, receipt="LATE123456")
    assert pay.row()["receipt"] == "LATE123456"
    pay.callback(1032)
    assert pay.state() == ("SUCCESS", "PAID")


def test_wrong_amount_is_never_success(pay, q):
    pay.callback(0, amount=1)
    assert pay.state() == ("PENDING", "AMOUNT_MISMATCH")
    q.result(0)
    pay.work()
    assert pay.state() == ("PENDING", "AMOUNT_MISMATCH")
    pay.callback(0, amount=10.0)
    pay.work()
    assert pay.state() == ("SUCCESS", "PAID")


def test_one_receipt_cannot_pay_two_requests(pay, shop, world, q):
    q.result(0)
    pay.callback(0, receipt="SAME123456")
    pay.work()
    second = Payment(shop, world, q)
    second.callback(0, receipt="SAME123456")
    second.work()
    assert second.state() == ("PENDING", "RECEIPT_CONFLICT")


# ------------------------------------------------------------------ result codes
@pytest.mark.parametrize("code, expected", [
    (1, ("FAILED", "INSUFFICIENT_FUNDS")), (1032, ("CANCELLED", "CANCELLED_BY_CUSTOMER")),
    (2001, ("FAILED", "WRONG_PIN")), (1019, ("TIMEOUT", "EXPIRED")), (1001, ("PENDING", "CUSTOMER_BUSY")),
    (1025, ("PENDING", "PROMPT_ERROR")), (9999, ("PENDING", "PROMPT_ERROR")), (1037, ("PENDING", "NO_RESPONSE")),
    (424242, ("PENDING", "UNRECOGNISED_CODE"))])
@pytest.mark.parametrize("source", ["callback", "query"])
def test_every_code(pay, q, code, expected, source):
    if source == "callback":
        pay.callback(code)
    else:
        q.result(code)
        pay.work()
    assert pay.state() == expected and pay.row()["code"] == code
    assert (pay.row()["next"] is None) == (expected[0] != "PENDING")


def test_4999_and_errors_change_nothing(pay, q):
    for verdict in ((200, {"ResponseCode": "0", "ResultCode": "4999", "ResultDesc": "processing"}),
                    (429, {}), (503, {"errorCode": "500.003.02", "errorMessage": "Spike arrest violation"}),
                    (500, {"errorCode": "500.001.1001", "errorMessage": ""}), (502, {})):
        q.verdict = verdict
        pay.work()
        assert pay.state() == ("PENDING", None) and pay.row()["next"] is not None, verdict


# ------------------------------------------------------------------ 1037
def test_1037_times_out_after_ten_minutes(pay, q):
    pay.callback(1037)
    q.result(1037)
    pay.age(400)
    pay.work()
    assert pay.state() == ("PENDING", "NO_RESPONSE")
    pay.age(601)
    pay.work()
    assert pay.state() == ("TIMEOUT", "NO_RESPONSE") and pay.row()["next"] is not None  # still watched


def test_1037_times_out_even_if_the_query_stops_answering(pay, q):
    pay.callback(1037)
    pay.age(601)
    q.verdict = (502, {})
    pay.work()
    assert pay.state() == ("TIMEOUT", "NO_RESPONSE")


def test_1037_stays_open_while_safaricom_says_processing(pay, q):
    pay.callback(1037)
    pay.age(601)
    pay.work()
    assert pay.state() == ("PENDING", "NO_RESPONSE")


def test_a_late_success_replaces_a_1037_timeout(pay, q):
    pay.age(700)
    pay.callback(1037)
    assert pay.state() == ("TIMEOUT", "NO_RESPONSE")
    pay.callback(0)
    assert pay.state() == ("TIMEOUT", "NO_RESPONSE")  # not until confirmed
    q.result(0)
    pay.work()
    assert pay.state() == ("SUCCESS", "PAID")


def test_nothing_replaces_a_final_failure(pay, q):
    pay.callback(1032)
    pay.callback(0)
    q.result(0)
    pay.work()
    assert pay.state() == ("CANCELLED", "CANCELLED_BY_CUSTOMER")


# ------------------------------------------------------------------ giving up
def test_after_24_hours_it_is_unconfirmed_not_failed(pay, q):
    pay.age(results.GIVE_UP_AFTER + 1)
    pay.work()
    assert pay.state() == ("PENDING", "UNCONFIRMED") and pay.row()["next"] is None


def test_the_schedule():
    assert [results.next_delay(a) for a in (0, 61, 130, 301, 600, 3600)] == [60, 59, 170, 299, 3000, 3600]
    assert results.next_delay(results.GIVE_UP_AFTER - 10) == 10
    assert results.next_delay(results.GIVE_UP_AFTER) is None


# ------------------------------------------------------------------ callbacks that must do nothing
def test_fake_duplicate_and_junk_callbacks(pay, shop, world, q):
    count = lambda: world.sql("SELECT COUNT(*) FROM callbacks WHERE stk_request_id = :i", i=pay.id).scalar()
    pay.callback(0, token="0" * 64)
    pay.callback(0, token="not-a-token")
    assert count() == 0 and pay.state() == ("PENDING", None)
    pay.callback(0, checkout="ws_CO_someone_elses")
    assert pay.state() == ("PENDING", None)
    url = f"/api/v1/callbacks/stk/{pay.token}"
    client = TestClient(shop.app)
    for junk in (b"", b"not json", b"[]", b'{"Body":{}}', b"[" * 5000, b"x" * (callbacks.MAX_BODY + 1),
                 b'{"Body":{"stkCallback":{"CheckoutRequestID":1,"ResultCode":0}}}'):
        assert client.post(url, content=junk).status_code == 200, junk[:40]
    assert pay.state() == ("PENDING", None)
    before = count()
    pay.callback(1032)
    pay.callback(1032)
    assert count() == min(before + 1, callbacks.MAX_PER_REQUEST)
    for code in range(100, 130):
        pay.callback(code)
    assert count() == callbacks.MAX_PER_REQUEST


def test_callback_before_the_push_reply_is_saved(pay, world, q):
    world.sql("UPDATE stk_requests SET status = 'INITIATED', checkout_request_id = NULL WHERE id = :i", i=pay.id)
    pay.callback(0)
    assert pay.row()["push"] == "ACCEPTED"
    q.result(0)
    pay.work()
    assert pay.state() == ("SUCCESS", "PAID")


def test_an_unprocessed_callback_is_picked_up(pay, world, q):
    with Session(get_engine()) as db:
        saved = callbacks.store(db, "sandbox", pay.token, json.dumps(pay.body(1)).encode(), "1.2.3.4")
    world.sql("UPDATE callbacks SET received_at = NOW() - INTERVAL 1 MINUTE WHERE id = :i", i=saved)
    with Session(get_engine()) as db:
        callbacks.process_waiting(db)
    assert pay.state() == ("FAILED", "INSUFFICIENT_FUNDS")


def test_two_workers_ask_once(pay, q, shop):
    import threading
    q.result(0)
    pay.world.sql("UPDATE stk_requests SET next_query_at = NOW() WHERE id = :i", i=pay.id)
    barrier = threading.Barrier(2)

    def work():
        barrier.wait()
        with Session(get_engine()) as db:
            reconcile.run_due(db, shop.app.state.settings, shop.app.state.daraja, get_encryption_service())

    threads = [threading.Thread(target=work) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert len(q.queries) == 1 and pay.state() == ("SUCCESS", "PAID")


def test_logs_hold_no_token(pay, caplog):
    caplog.set_level("DEBUG", logger="app")
    pay.callback(1032)
    assert pay.token not in caplog.text


def test_a_failure_cannot_override_an_unconfirmed_success(pay, q):
    pay.callback(0, receipt="KEEP123456")
    pay.callback(1032)
    assert pay.state() == ("PENDING", None)
    q.result(0)
    pay.work()
    assert pay.state() == ("SUCCESS", "PAID") and pay.row()["receipt"] == "KEEP123456"


# ------------------------------------------------------------------ the two environments
def test_live_refuses_everything_from_sandbox(pay, shop, world, q, app):
    with deployment(app, "production"):
        assert shop.push().status_code == 401  # the sandbox key
        assert shop.read(pay.id).status_code == 401
        pay.callback(1032)  # the sandbox callback address
        q.result(0)
        pay.work()  # the live worker ignores sandbox rows
        admin = login(app, shop.org.admin)
        r = admin.get("/organization/credentials/sandbox")
        assert r.json()["error"]["code"] == "WRONG_ENVIRONMENT"
        r = admin.post("/clients", {"name": "x", "environment": "sandbox"})
        assert r.json()["error"]["code"] == "WRONG_ENVIRONMENT"
    assert pay.state() == ("PENDING", None) and q.queries == []


def test_sandbox_refuses_live_clients_and_credentials(app, org):
    admin = login(app, org.admin)
    assert admin.post("/clients", {"name": "x", "environment": "production"}).status_code == 409
    assert admin.get("/organization/credentials/production").status_code == 409


def test_a_database_belongs_to_one_environment(app, world):
    live = app.state.settings.model_copy(update={"payment_environment": "production"})
    saved = world.sql("SELECT environment FROM deployment_identity WHERE id = 1").scalar()
    world.sql("DELETE FROM deployment_identity")
    world.sql("INSERT INTO deployment_identity VALUES (1, 'sandbox')")
    try:
        with Session(get_engine()) as db:
            identity.claim(db, app.state.settings)
            with pytest.raises(identity.WrongDatabaseError):
                identity.claim(db, live)
    finally:
        world.sql("DELETE FROM deployment_identity")
        if saved:
            world.sql("INSERT INTO deployment_identity VALUES (1, :e)", e=saved)


def test_super_admin_has_no_way_to_payments(pay, root):
    for path in ("/merchant/stk/requests/", "/platform/transactions/", "/platform/callbacks/"):
        assert root.get(f"{path}{pay.id}").status_code in (401, 404)


# ------------------------------------------------------------------ going live
def _request(app, **over):
    tag = secrets.token_hex(4)
    body = {"organization_name": f"Live {tag}", "contact_email": f"c-{tag}@example.com",
            "admin_name": "Admin", "admin_email": f"a-{tag}@example.com", **over}
    return body, TestClient(app, headers={"Sec-Fetch-Site": "same-origin"}).post("/api/v1/live-requests", json=body)


@pytest.fixture
def clean(world):
    yield
    made = [r[0] for r in world.sql("SELECT organization_id FROM live_account_requests"
                                    " WHERE organization_id IS NOT NULL").all()]
    world.sql("DELETE FROM live_account_requests")
    for o in made:
        world.sql("DELETE FROM audit_logs WHERE organization_id = :o", o=o)
        world.sql("DELETE FROM users WHERE organization_id = :o", o=o)
        world.sql("DELETE FROM roles WHERE organization_id = :o", o=o)
        world.sql("DELETE FROM organizations WHERE id = :o", o=o)


def test_live_requests_exist_only_on_live(app, clean):
    assert _request(app)[1].status_code == 404
    assert TestClient(app).get("/go-live").status_code == 404
    with deployment(app, "production"):
        assert "Request a live account" in TestClient(app).get("/go-live").text


def test_upgrade_redirects_from_sandbox(app):
    before = app.state.settings
    app.state.settings = before.model_copy(update={"live_app_url": "https://live.example.com/"})
    try:
        r = TestClient(app).get("/upgrade", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "https://live.example.com/go-live"
    finally:
        app.state.settings = before


def test_super_admin_approves_a_live_request(app, root, org, clean):
    with deployment(app, "production"):
        body, r = _request(app)
        assert r.status_code == 202
        assert _request(app, admin_email=body["admin_email"])[1].status_code == 202  # no duplicate, no hint
        found = [x for x in root.get("/platform/live-requests").json()["data"]
                 if x["admin_email"] == body["admin_email"]]
        assert len(found) == 1
        assert login(app, org.admin).get("/platform/live-requests").status_code == 403
        path = f"/platform/live-requests/{found[0]['id']}/approve"
        made = root.post(path)
        assert made.status_code == 201, made.text
        assert made.json()["data"]["name"] == body["organization_name"]
        assert root.post(path).status_code == 409


def test_reject_and_rate_limit(app, root, clean):
    with deployment(app, "production"):
        codes = [_request(app)[1].status_code for _ in range(6)]
        assert codes == [202] * 5 + [429]
        first = root.get("/platform/live-requests").json()["data"][0]["id"]
        path = f"/platform/live-requests/{first}/reject"
        assert root.post(path, {"reason": "Not verified"}).status_code == 200
        assert root.post(f"/platform/live-requests/{first}/approve").status_code == 409


def test_live_request_is_same_origin_only(app, clean):
    with deployment(app, "production"):
        r = TestClient(app, headers={"Sec-Fetch-Site": "cross-site"}).post("/api/v1/live-requests", json={})
        assert r.status_code == 403
