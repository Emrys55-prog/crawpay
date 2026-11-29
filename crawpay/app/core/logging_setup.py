"""Logging: console always, a daily file optionally, secrets redacted, request ID on every line.

Why a custom formatter: redaction is applied to the FINAL text (message + traceback), so a
secret cannot slip through via %-arguments, exception messages or third-party libraries.
This is a safety net, not a licence to log secrets: never pass them to a logger at all.
"""
from __future__ import annotations

import logging
import logging.config
import re
from datetime import date
from typing import Any

from app.core.config import Settings
from app.core.context import request_id_var

_REDACTED = "[REDACTED]"

# user:password@host in connection strings / URLs
_URL_CREDENTIALS = re.compile(r"(://[^:/@\s]+:)([^@/\s]+)(@)")
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
# password=..., "consumer_secret": "...", token: ..., Authorization: ... (also inside dict/JSON reprs)
_SENSITIVE_KV = re.compile(
    r"(?i)\b([\w-]*(?:password|passwd|passkey|secret|token|api[_-]?key|consumer[_-]?key|authorization|credential)[\w-]*)"
    r"([\"']?\s*[:=]\s*[\"']?)(?!\[REDACTED)([^\s\"',;&}\]]+)"
)
_KEY_MATERIAL = re.compile(r"base64:[A-Za-z0-9+/]{16,}={0,2}")
_ENCRYPTED_PAYLOAD = re.compile(r"\bv\d+:[A-Za-z0-9+/]{16,}={0,2}")
# Kenyan mobile numbers: 2547XXXXXXXX, +2541XXXXXXXX, 07XXXXXXXX, 01XXXXXXXX
_PHONE = re.compile(r"(?<![\d])(?:\+?254|0)[17]\d{8}(?!\d)")


def _mask_phone(match: re.Match[str]) -> str:
    whole = match.group(0)
    return whole[:3] + "*" * (len(whole) - 6) + whole[-3:]


def redact(text: str) -> str:
    text = _URL_CREDENTIALS.sub(rf"\1{_REDACTED}\3", text)
    text = _BEARER.sub(f"Bearer {_REDACTED}", text)
    text = _SENSITIVE_KV.sub(rf"\1\2{_REDACTED}", text)
    text = _KEY_MATERIAL.sub(f"base64:{_REDACTED}", text)
    text = _ENCRYPTED_PAYLOAD.sub(f"v1:{_REDACTED}", text)
    return _PHONE.sub(_mask_phone, text)


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


def build_logging_config(settings: Settings) -> dict[str, Any]:
    handlers: dict[str, Any] = {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
            "filters": ["request_id"],
        }
    }

    if settings.log_to_file:
        try:
            settings.log_dir.mkdir(parents=True, exist_ok=True)
            # Plain FileHandler (no size rotation): on Windows a rotating handler fails with
            # PermissionError when two processes (e.g. uvicorn --reload) hold the file.
            handlers["file"] = {
                "class": "logging.FileHandler",
                "filename": str(settings.log_dir / f"app-{date.today().isoformat()}.log"),
                "encoding": "utf-8",
                "delay": True,
                "formatter": "standard",
                "filters": ["request_id"],
            }
        except OSError as exc:
            print(f"WARNING: cannot write logs to {settings.log_dir}: {exc}. Logging to console only.")

    active = list(handlers)
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "standard": {
                "()": "app.core.logging_setup.RedactingFormatter",
                "fmt": "%(asctime)s %(levelname)-8s %(name)s [%(request_id)s] %(message)s",
            }
        },
        "filters": {"request_id": {"()": "app.core.logging_setup.RequestIdFilter"}},
        "handlers": handlers,
        "root": {"level": settings.log_level, "handlers": active},
        "loggers": {
            "uvicorn": {"handlers": active, "level": "INFO", "propagate": False},
            "uvicorn.error": {"handlers": active, "level": "INFO", "propagate": False},
            # uvicorn's access log prints the raw URL (query strings, secret path tokens).
            # RequestContextMiddleware writes our own safe access line instead.
            "uvicorn.access": {"handlers": [], "level": "WARNING", "propagate": False},
            # SQL statements and bound parameters must never be logged.
            "sqlalchemy.engine": {"level": "WARNING"},
        },
    }


def configure_logging(settings: Settings) -> None:
    logging.config.dictConfig(build_logging_config(settings))
