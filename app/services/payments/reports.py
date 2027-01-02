"""Summaries of one organization's payments. Days are Nairobi days."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.services.auth.db import one, rows
from app.services.payments.dashboard import EAT, _cell, _utc_start, today

MAX_DAYS = 366
_TOTALS = ("COUNT(*) AS attempts, COALESCE(SUM(t.status = 'SUCCESS'), 0) AS successful,"
           " COALESCE(SUM(t.status <> 'PENDING'), 0) AS finished,"
           " COALESCE(SUM(IF(t.status = 'SUCCESS', t.amount, 0)), 0) AS total")


def _figures(row: dict) -> dict:
    finished, successful = int(row["finished"]), int(row["successful"])
    return {"attempts": int(row["attempts"]), "successful": successful, "total": int(row["total"]),
            "success_rate": round(100 * successful / finished, 1) if finished else None}


def date_range(date_from: date | None, date_to: date | None) -> tuple[date, date]:
    """The last 30 days unless told otherwise."""
    last = date_to or today()
    first = date_from or last - timedelta(days=29)
    if first > last or (last - first).days >= MAX_DAYS:
        raise AppError(422, "VALIDATION_ERROR", f"Choose a range of 1 to {MAX_DAYS} days.")
    return first, last


def _between(organization_id: int, first: date, last: date) -> tuple[str, dict]:
    return (" WHERE t.organization_id = :o AND t.created_at >= :f AND t.created_at < :u",
            {"o": organization_id, "f": _utc_start(first), "u": _utc_start(last + timedelta(days=1))})


def overview(db: Session, organization_id: int) -> dict:
    """Today, 7 and 30 days, each against the same stretch of time just before it."""
    now = datetime.now(timezone.utc).astimezone(EAT).replace(tzinfo=None) - timedelta(hours=3)  # naive UTC
    result = {}
    for name, days in (("today", 1), ("last_7_days", 7), ("last_30_days", 30)):
        start, length = _utc_start(today() - timedelta(days=days - 1)), timedelta(days=days)
        figures = []
        for low, high in ((start, now + timedelta(seconds=1)), (start - length, now - length)):
            figures.append(_figures(one(
                db, f"SELECT {_TOTALS} FROM transactions t WHERE t.organization_id = :o"
                    " AND t.created_at >= :f AND t.created_at < :u", o=organization_id, f=low, u=high)))
        result[name] = {**figures[0], "previous": figures[1]}
    return result


def takings(db: Session, organization_id: int, first: date, last: date, group: str) -> list[dict]:
    """Every day or month in the range, including the empty ones."""
    clause, params = _between(organization_id, first, last)
    fmt = "%Y-%m" if group == "month" else "%Y-%m-%d"
    found = {r["period"]: r for r in rows(
        db, f"SELECT DATE_FORMAT(t.created_at + INTERVAL 3 HOUR, :fmt) AS period, {_TOTALS}"
            f" FROM transactions t{clause} GROUP BY period", fmt=fmt, **params)}
    periods = dict.fromkeys((first + timedelta(days=n)).strftime(fmt) for n in range((last - first).days + 1))
    empty = {"attempts": 0, "successful": 0, "finished": 0, "total": 0}
    return [{"period": p, **_figures(found.get(p, empty)), "finished": int(found.get(p, empty)["finished"])}
            for p in periods]


def takings_csv(items: list[dict]) -> str:
    lines = ["period,attempts,successful,total,success_rate"]
    lines += [",".join(_cell(i[k]) for k in ("period", "attempts", "successful", "total", "success_rate")) for i in items]
    return "\r\n".join(lines) + "\r\n"


def by_client(db: Session, organization_id: int, first: date, last: date) -> list[dict]:
    clause, params = _between(organization_id, first, last)
    found = rows(db, f"SELECT c.id AS client_id, c.name AS client, {_TOTALS} FROM transactions t"
                     " JOIN clients c ON c.id = t.client_id AND c.organization_id = t.organization_id"
                     f"{clause} GROUP BY c.id, c.name ORDER BY total DESC, c.name", **params)
    return [{"client_id": r["client_id"], "client": r["client"], **_figures(r)} for r in found]


def failures(db: Session, organization_id: int, first: date, last: date) -> list[dict]:
    clause, params = _between(organization_id, first, last)
    found = rows(db, "SELECT t.status, COALESCE(t.outcome_reason, 'UNSPECIFIED') AS reason, COUNT(*) AS count,"
                     f" SUM(t.amount) AS total FROM transactions t{clause}"
                     " AND t.status IN ('FAILED', 'CANCELLED', 'TIMEOUT')"
                     " GROUP BY t.status, reason ORDER BY count DESC, reason", **params)
    return [{**r, "total": int(r["total"])} for r in found]
