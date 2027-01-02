"""Safe, tenant-scoped diagnostics for the dashboard."""
import json
import re

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services.auth.db import one, rows
from app.services.security.encryption import EncryptionError, EncryptionService, context

_SENSITIVE = re.compile(r"password|secret|passkey|token|authorization|signature|api.?key|consumer.?key", re.I)
_PHONE = re.compile(r"(?<!\d)(?:\+?254|0)[\s()-]*[17](?:[\s()-]*\d){8}(?!\d)")
_CREDENTIAL = re.compile(r"(?i)bearer\s+[^\s,;]+|(?:whsec_|(?:cp|mk|sk)_(?:test|live)_)[A-Za-z0-9_+/=.-]+")
_ASSIGNMENT = re.compile(r"(?i)(password|secret|passkey|token|authorization|signature|api.?key)\s*[:=]\s*[^\s,;]+")


def redact(value):
    if isinstance(value, dict):
        return {k: "[redacted]" if _SENSITIVE.search(str(k)) else redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return _ASSIGNMENT.sub("[redacted]", _CREDENTIAL.sub("[redacted]", _PHONE.sub("[phone redacted]", value)))
    if isinstance(value, int) and not isinstance(value, bool) and _PHONE.fullmatch(str(value)):
        return "[phone redacted]"
    return value


def safe_text(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return json.dumps(redact(json.loads(value)), indent=2, ensure_ascii=False)
    except (ValueError, TypeError):
        if value.lstrip().startswith(("{", "[")):
            return "[Incomplete JSON response omitted]"
        return redact(value)


def inspect(db: Session, encryption: EncryptionService, organization_id: int, client_id: int, delivery_id: int) -> dict:
    row = one(db, "SELECT d.id, d.event_id, d.event, d.status, d.attempts, d.last_http_status, d.last_error,"
                  " d.payload, d.last_response_enc, d.created_at, c.environment"
                  " FROM webhook_deliveries d JOIN clients c ON c.id = d.client_id AND c.organization_id = d.organization_id"
                  " WHERE d.organization_id = :o AND d.client_id = :c AND d.id = :i",
              o=organization_id, c=client_id, i=delivery_id)
    if row is None:
        raise AppError(404, "NOT_FOUND", "Delivery not found.")
    response = None
    if row["last_response_enc"]:
        try:
            response = encryption.decrypt(row["last_response_enc"], context(organization_id, row["environment"], "webhook_response"))
        except EncryptionError:
            pass
    history = rows(db, "SELECT result, http_status, duration_ms, created_at FROM webhook_attempts"
                       " WHERE organization_id = :o AND delivery_id = :i ORDER BY id", o=organization_id, i=delivery_id)
    return {"id": row["id"], "event_id": row["event_id"], "event": row["event"], "status": row["status"],
            "attempts": row["attempts"], "last_http_status": row["last_http_status"], "last_error": row["last_error"],
            "created_at": row["created_at"], "payload": safe_text(row["payload"]), "response": safe_text(response),
            "history": history, "signature_header": "webhook-signature"}
