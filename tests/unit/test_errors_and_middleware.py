import logging

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy.exc import OperationalError

from app.core.errors import AppError
from app.db.session import get_db
from app.factory import create_app


class Payment(BaseModel):
    amount: int
    phone: str


@pytest.fixture
def app(make_settings):
    app = create_app(make_settings(), setup_logging=False)

    @app.get("/boom")
    def boom():
        raise RuntimeError("db exploded password=hunter2 at C:/secret/path.py")

    @app.get("/conflict")
    def conflict():
        raise AppError(409, "DUPLICATE_PAYMENT", "This payment was already submitted.")

    @app.get("/callbacks/{token}")
    def callback(token: str):
        return {"ok": True}

    @app.post("/pay")
    def pay(payment: Payment):
        return {"ok": True}

    return app


@pytest.fixture
def client(app):
    return TestClient(app)


# ---------------------------------------------------------------- error format
def test_unhandled_exception_returns_a_generic_500_with_request_id(client):
    r = client.get("/boom")
    assert r.status_code == 500
    body = r.json()
    assert body["success"] is False and body["error"]["code"] == "INTERNAL_ERROR"
    assert body["error"]["request_id"] == r.headers["X-Request-ID"]
    assert "hunter2" not in r.text and "secret" not in r.text and "exploded" not in r.text


def test_unhandled_exception_is_logged_with_traceback(client, caplog):
    with caplog.at_level(logging.ERROR, logger="app.errors"):
        client.get("/boom")
    assert any(rec.exc_info for rec in caplog.records)   # full detail is kept for developers


def test_500_responses_still_carry_security_headers(client):
    r = client.get("/boom")
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["Cache-Control"] == "no-store"


def test_app_error_uses_the_standard_envelope(client):
    r = client.get("/conflict")
    assert r.status_code == 409
    assert r.json()["message"] == "This payment was already submitted."
    assert r.json()["error"]["code"] == "DUPLICATE_PAYMENT"


def test_unknown_route_is_a_json_404(client):
    r = client.get("/nope")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_wrong_method_is_a_json_405_and_keeps_the_allow_header(client):
    r = client.post("/health")
    assert r.status_code == 405
    assert r.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert "GET" in r.headers["Allow"]


def test_validation_errors_never_echo_the_submitted_values(client):
    r = client.post("/pay", json={"amount": "abc-SECRET-VALUE", "phone": ["254712345678"]})
    assert r.status_code == 422
    body = r.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert "SECRET-VALUE" not in r.text and "254712345678" not in r.text
    fields = {tuple(d["loc"]) for d in body["error"]["details"]}
    assert ("body", "amount") in fields and ("body", "phone") in fields


def test_head_request_works_on_health(client):
    assert client.head("/health").status_code == 200


# ---------------------------------------------------------------- request id
def test_request_id_is_generated_and_unique(client):
    a, b = client.get("/health"), client.get("/health")
    assert len(a.headers["X-Request-ID"]) == 32 and a.headers["X-Request-ID"] != b.headers["X-Request-ID"]


def test_a_valid_incoming_request_id_is_kept(client):
    assert client.get("/health", headers={"X-Request-ID": "trace-ABC_123.x"}).headers["X-Request-ID"] == "trace-ABC_123.x"


@pytest.mark.parametrize("bad", ["short", "has spaces in it!!", "<script>alert(1)</script>", "x" * 200])
def test_an_unsafe_incoming_request_id_is_replaced(client, bad):
    rid = client.get("/health", headers={"X-Request-ID": bad}).headers["X-Request-ID"]
    assert rid != bad and len(rid) == 32


# ---------------------------------------------------------------- access log
def test_access_log_uses_the_route_template_not_the_secret_token(client, caplog):
    with caplog.at_level(logging.INFO, logger="app.request"):
        client.get("/callbacks/s3cr3t-token-value?consumer_secret=abc")
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "/callbacks/{token}" in text and "-> 200" in text
    assert "s3cr3t-token-value" not in text and "consumer_secret" not in text


def test_access_log_hides_unmatched_paths(client, caplog):
    with caplog.at_level(logging.INFO, logger="app.request"):
        client.get("/guess/this/secret-ish/path")
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "(unmatched)" in text and "secret-ish" not in text


# ---------------------------------------------------------------- security headers
def test_security_headers_on_api_responses(client):
    h = client.get("/health").headers
    assert h["X-Content-Type-Options"] == "nosniff"
    assert h["X-Frame-Options"] == "DENY"
    assert h["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert h["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in h["Content-Security-Policy"]
    assert "Strict-Transport-Security" not in h   # not in development: HSTS over plain http is meaningless


def _prod_client(make_settings):
    settings = make_settings(app_env="production", app_url="https://pay.example.com", allowed_hosts="pay.example.com", db_password="x")
    return TestClient(create_app(settings, setup_logging=False), base_url="https://pay.example.com")


def test_hsts_only_in_production(make_settings):
    assert _prod_client(make_settings).get("/health").headers["Strict-Transport-Security"] == "max-age=31536000"


def test_docs_exist_in_development_without_the_strict_csp(client):
    r = client.get("/docs")
    assert r.status_code == 200 and "Content-Security-Policy" not in r.headers


def test_docs_are_disabled_in_production(make_settings):
    c = _prod_client(make_settings)
    assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404


def test_unknown_host_header_is_rejected_but_still_gets_headers_and_id(client):
    r = client.get("/health", headers={"Host": "evil.example"})
    assert r.status_code == 400
    assert "X-Request-ID" in r.headers and r.headers["X-Content-Type-Options"] == "nosniff"


# ---------------------------------------------------------------- health / database
class _BrokenSession:
    def execute(self, *a, **k):
        raise OperationalError("SELECT 1", {}, Exception("Access denied for user 'x'@'h' (password=hunter2)"))

    def close(self):
        pass


def _broken_db():
    yield _BrokenSession()


def test_health_db_hides_database_error_details(app, client, caplog):
    app.dependency_overrides[get_db] = _broken_db
    with caplog.at_level(logging.ERROR, logger="app.health"):
        r = client.get("/health/db")
    assert r.status_code == 503 and r.json()["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert "hunter2" not in r.text and "Access denied" not in r.text
    assert caplog.records  # the real reason is logged for the developer
