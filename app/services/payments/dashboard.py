"""What an organization's own users may read about payments. Every query is scoped by the session's organization."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services.auth.db import one, rows, scalar

EAT = timezone(timedelta(hours=3))  # Kenya has no daylight saving
EXPORT_LIMIT = 10_000
STATUSES = ("PENDING", "SUCCESS", "FAILED", "CANCELLED", "TIMEOUT")

_FROM = (" FROM transactions t JOIN clients c ON c.id = t.client_id AND c.organization_id = t.organization_id"
         " JOIN stk_requests s ON s.id = t.stk_request_id")
_LIST = ("SELECT t.id, t.client_id, c.name AS client, t.merchant_reference, t.phone, t.amount, t.status,"
         " t.outcome_reason, t.receipt_number, t.created_at" + _FROM)


def mask(phone: str) -> str:
    return phone[:6] + "***" + phone[-3:]


def stamp(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def _public(row: dict) -> dict:
    return {**row, "phone": mask(row["phone"]), "amount": int(row["amount"]), "created_at": stamp(row["created_at"])}


def _utc_start(day: date) -> datetime:
    """Midnight in Nairobi, as the naive UTC value the database stores."""
    return datetime(day.year, day.month, day.day, tzinfo=EAT).astimezone(timezone.utc).replace(tzinfo=None)


def today() -> date:
    return datetime.now(EAT).date()


def _where(organization_id: int, *, status=None, client_id=None, date_from: date | None = None,
           date_to: date | None = None, q: str | None = None) -> tuple[str, dict]:
    where, params = ["t.organization_id = :o"], {"o": organization_id}
    if status:
        where.append("t.status = :s")
        params["s"] = status
    if client_id:
        where.append("t.client_id = :c")
        params["c"] = client_id
    if date_from and date_to and date_from > date_to:
        raise AppError(422, "VALIDATION_ERROR", "The start date is after the end date.")
    if date_from:
        where.append("t.created_at >= :f")
        params["f"] = _utc_start(date_from)
    if date_to:
        where.append("t.created_at < :u")
        params["u"] = _utc_start(date_to + timedelta(days=1))
    if q:  # exact matches only, so the indexes are used
        ident = int(q) if q.isascii() and q.isdigit() and len(q) < 19 else 0
        where.append("(t.receipt_number = :q OR t.merchant_reference = :q OR t.id = :qi)")
        params.update(q=q, qi=ident)
    return " WHERE " + " AND ".join(where), params


def search(db: Session, organization_id: int, *, page: int, per_page: int, newest: bool, **filters):
    clause, params = _where(organization_id, **filters)
    total = scalar(db, "SELECT COUNT(*)" + _FROM + clause, **params)
    order = "DESC" if newest else "ASC"
    found = rows(db, f"{_LIST}{clause} ORDER BY t.created_at {order}, t.id {order} LIMIT :n OFFSET :k",
                 n=per_page, k=(page - 1) * per_page, **params)
    return [_public(r) for r in found], total


def detail(db: Session, organization_id: int, transaction_id: int) -> dict:
    row = one(db, "SELECT t.id, t.client_id, c.name AS client, t.merchant_reference, t.phone, t.amount, t.status,"
                  " t.outcome_reason, t.receipt_number, t.created_at, t.updated_at, t.result_code,"
                  " t.result_description, t.confirmed_at, s.account_reference, s.transaction_desc AS description,"
                  " s.status AS request_status, s.checkout_request_id, s.error_message, s.environment"
                  + _FROM + " WHERE t.id = :i AND t.organization_id = :o", i=transaction_id, o=organization_id)
    if row is None:
        raise AppError(404, "NOT_FOUND", "Payment not found.")
    return {**_public(row), "updated_at": stamp(row["updated_at"]), "confirmed_at": stamp(row["confirmed_at"])}


def summary(db: Session, organization_id: int, days: int) -> dict:
    first = today() - timedelta(days=days - 1)
    clause, params = _where(organization_id, date_from=first)
    by_status = {r["status"]: r for r in rows(
        db, "SELECT t.status, COUNT(*) AS n, SUM(t.amount) AS total FROM transactions t" + clause
            + " GROUP BY t.status", **params)}
    daily = {r["day"]: r for r in rows(
        db, "SELECT DATE(t.created_at + INTERVAL 3 HOUR) AS day, COUNT(*) AS n, SUM(t.amount) AS total"
            " FROM transactions t" + clause + " AND t.status = 'SUCCESS' GROUP BY day", **params)}
    series = []
    for offset in range(days):
        day = first + timedelta(days=offset)
        found = daily.get(day)
        series.append({"date": day.isoformat(), "count": found["n"] if found else 0,
                       "total": int(found["total"]) if found else 0})
    return {"days": days,
            "counts": {s: by_status[s]["n"] if s in by_status else 0 for s in STATUSES},
            "successful_total": int(by_status["SUCCESS"]["total"]) if "SUCCESS" in by_status else 0,
            "daily": series}


def _cell(value) -> str:
    """A spreadsheet runs text that starts like a formula; a leading quote stops that."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def export_csv(db: Session, organization_id: int, **filters) -> tuple[str, int]:
    clause, params = _where(organization_id, **filters)
    found = rows(db, f"{_LIST}{clause} ORDER BY t.created_at, t.id LIMIT :n", n=EXPORT_LIMIT + 1, **params)
    if len(found) > EXPORT_LIMIT:
        raise AppError(422, "EXPORT_TOO_LARGE", f"More than {EXPORT_LIMIT:,} payments match. Narrow the dates.")
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["id", "created_at_eat", "client", "merchant_reference", "phone", "amount", "status",
                     "outcome_reason", "receipt_number"])
    for r in found:
        when = r["created_at"].replace(tzinfo=timezone.utc).astimezone(EAT).strftime("%Y-%m-%d %H:%M:%S")
        writer.writerow([_cell(v) for v in (r["id"], when, r["client"], r["merchant_reference"], mask(r["phone"]),
                                            int(r["amount"]), r["status"], r["outcome_reason"], r["receipt_number"])])
    return out.getvalue(), len(found)


ATTENTION_MINUTES = 10


def attention(db: Session, organization_id: int, *, include_webhooks: bool = False) -> dict:
    """Payments whose outcome is unknown or overdue, and webhooks that gave up."""
    where = (" WHERE t.organization_id = :o AND t.status = 'PENDING'"
             " AND (s.status = 'UNKNOWN' OR t.created_at < NOW() - INTERVAL :m MINUTE)")
    params = {"o": organization_id, "m": ATTENTION_MINUTES}
    counts = one(db, "SELECT COALESCE(SUM(CASE WHEN s.status = 'UNKNOWN' THEN 1 ELSE 0 END), 0) AS unknown,"
                     " COALESCE(SUM(CASE WHEN s.status = 'UNKNOWN' THEN 0 ELSE 1 END), 0) AS overdue"
                     + _FROM + where, **params)
    found = rows(db, "SELECT t.id, t.client_id, c.name AS client, t.merchant_reference, t.phone, t.amount,"
                     " t.status, t.outcome_reason, t.receipt_number, t.created_at, s.status AS request_status,"
                     " (s.checkout_request_id IS NOT NULL AND s.checkout_request_id <> '') AS can_requery,"
                     " CASE WHEN s.status = 'UNKNOWN' THEN 'unknown' ELSE 'overdue' END AS attention_reason"
                     + _FROM + where + " ORDER BY t.created_at, t.id LIMIT 100", **params)
    webhooks = None
    deliveries = []
    if include_webhooks:
        webhooks = scalar(db, "SELECT COUNT(*) FROM webhook_deliveries WHERE organization_id = :o"
                              " AND status = 'EXHAUSTED'", o=organization_id)
        deliveries = rows(db, "SELECT d.id, d.client_id, c.name AS client, d.event, d.attempts,"
                              " d.last_http_status, d.created_at FROM webhook_deliveries d"
                              " JOIN clients c ON c.id = d.client_id AND c.organization_id = d.organization_id"
                              " WHERE d.organization_id = :o AND d.status = 'EXHAUSTED'"
                              " ORDER BY d.created_at, d.id LIMIT 100", o=organization_id)
        deliveries = [{**d, "created_at": stamp(d["created_at"])} for d in deliveries]
    return {"payments": [_public(r) for r in found],
            "counts": {k: int(v) for k, v in counts.items()},
            "failed_webhooks": webhooks, "webhook_deliveries": deliveries}


def deliveries(db: Session, organization_id: int, transaction_id: int) -> list[dict]:
    detail(db, organization_id, transaction_id)  # 404 for another organization's
    found = rows(db, "SELECT id, client_id, event, status, attempts, last_http_status, last_error, created_at,"
                     " delivered_at FROM webhook_deliveries WHERE organization_id = :o AND transaction_id = :t"
                     " ORDER BY id", o=organization_id, t=transaction_id)
    return [{**r, "created_at": stamp(r["created_at"]), "delivered_at": stamp(r["delivered_at"])} for r in found]


def receipt(db: Session, organization_id: int, transaction_id: int) -> dict:
    found = detail(db, organization_id, transaction_id)
    if found["status"] != "SUCCESS":
        raise AppError(409, "NOT_PAID", "Only a successful payment has a receipt.")
    name = scalar(db, "SELECT name FROM organizations WHERE id = :o", o=organization_id)
    keys = ("id", "receipt_number", "amount", "phone", "merchant_reference", "client", "created_at", "confirmed_at")
    return {"organization": name, **{k: found[k] for k in keys}}
