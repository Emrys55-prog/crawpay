import logging

import pytest

from app.core.context import request_id_var
from app.core.logging_setup import RedactingFormatter, RequestIdFilter, build_logging_config, configure_logging, redact


@pytest.mark.parametrize(
    "text, secret",
    [
        ("login password=hunter2 failed", "hunter2"),
        ("payload {'consumer_secret': 'AbCdEf123456'}", "AbCdEf123456"),
        ('json {"passkey": "bfb279f9aa9bdbcf158e97dd71a467cd"}', "bfb279f9aa9bdbcf158e97dd71a467cd"),
        ("callback_token=3f9a8c7d6e5b4a39", "3f9a8c7d6e5b4a39"),
        ("Authorization: Bearer eyJhbGciOi.payload.sig", "eyJhbGciOi"),
        ("dsn mysql+pymysql://app_user:S3cretPw@127.0.0.1/db", "S3cretPw"),
        ("key base64:AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=", "AAECAwQFBgcICQoLDA0ODxAREhMU"),
        ("stored v1:Zm9vYmFyYmF6cXV4cXV1eHF1dXh0ZXN0dGVzdA==", "Zm9vYmFyYmF6cXV4"),
    ],
)
def test_secrets_are_redacted(text, secret):
    assert secret not in redact(text)
    assert "[REDACTED]" in redact(text)


@pytest.mark.parametrize("phone", ["254712345678", "+254112345678", "0712345678"])
def test_phone_numbers_are_masked_but_stay_recognisable(phone):
    masked = redact(f"STK sent to {phone} ok")
    assert phone not in masked
    assert masked.count("*") == len(phone.lstrip("+")) - 6 or masked.count("*") == len(phone) - 6
    assert masked.endswith(" ok") and phone[-3:] in masked


def test_ordinary_text_is_untouched():
    line = "GET /health -> 200 (1.2 ms) order ORD-1234 amount 100.00"
    assert redact(line) == line


def test_longer_digit_runs_are_not_mistaken_for_phones():
    assert redact("id 12547123456789012") == "id 12547123456789012"


def test_redaction_also_covers_tracebacks():
    formatter = RedactingFormatter("%(message)s")
    try:
        raise RuntimeError("connect failed password=hunter2")
    except RuntimeError:
        import sys

        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "boom", None, sys.exc_info())
    assert "hunter2" not in formatter.format(record)


def test_request_id_filter_stamps_records():
    token = request_id_var.set("abc12345")
    try:
        record = logging.LogRecord("t", logging.INFO, __file__, 1, "m", None, None)
        assert RequestIdFilter().filter(record) and record.request_id == "abc12345"
    finally:
        request_id_var.reset(token)
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "m", None, None)
    RequestIdFilter().filter(record)
    assert record.request_id == "-"


@pytest.fixture
def restore_logging():
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    yield
    for handler in root.handlers:
        if handler not in saved[0]:
            handler.close()
    root.handlers[:], root.level = saved[0], saved[1]


def test_file_logging_is_off_by_default_and_on_when_enabled(make_settings):
    assert "file" not in build_logging_config(make_settings(log_to_file=False))["handlers"]
    cfg = build_logging_config(make_settings(log_to_file=True))
    assert cfg["handlers"]["file"]["filename"].endswith(".log")
    assert cfg["loggers"]["uvicorn.access"]["handlers"] == []   # raw-URL access log stays off


def test_configured_file_log_redacts_and_stamps_request_id(make_settings, tmp_path, restore_logging):
    settings = make_settings(log_to_file=True, log_level="DEBUG")
    configure_logging(settings)
    token = request_id_var.set("req-12345678")
    try:
        logging.getLogger("app.test").info("charging 254712345678 with passkey=topsecret")
    finally:
        request_id_var.reset(token)
    for handler in logging.getLogger().handlers:
        handler.flush()
    content = next((tmp_path / "logs").glob("app-*.log")).read_text(encoding="utf-8")
    assert "req-12345678" in content
    assert "topsecret" not in content and "254712345678" not in content
