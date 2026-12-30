"""Figures for an organization's own dashboard. There is no platform version of these routes."""
from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.security import Principal, client_ip, require
from app.db.session import get_db
from app.services.auth import audit
from app.services.payments import reports

router = APIRouter(prefix="/reports", tags=["reports"])


def _ok(data) -> dict:
    return {"success": True, "data": data}


def period(date_from: date | None = Query(None, ge=date(2000, 1, 1), le=date(2100, 1, 1)),
           date_to: date | None = Query(None, ge=date(2000, 1, 1), le=date(2100, 1, 1))) -> tuple[date, date]:
    return reports.date_range(date_from, date_to)


@router.get("/overview")
def overview(p: Principal = Depends(require("transactions.view")), db: Session = Depends(get_db)) -> dict:
    return _ok(reports.overview(db, p.organization_id))


@router.get("/takings")
def takings(group: Literal["day", "month"] = "day", span: tuple = Depends(period),
            p: Principal = Depends(require("transactions.view")), db: Session = Depends(get_db)) -> dict:
    return _ok(reports.takings(db, p.organization_id, *span, group))


@router.get("/takings/export")
def export_takings(request: Request, group: Literal["day", "month"] = "day", span: tuple = Depends(period),
                   p: Principal = Depends(require("transactions.export", recent=True)),
                   db: Session = Depends(get_db)) -> Response:
    content = reports.takings_csv(reports.takings(db, p.organization_id, *span, group))
    audit.record(db, "report.exported", user_id=p.user_id, organization_id=p.organization_id,
                 ip=client_ip(request), details={"from": span[0].isoformat(), "to": span[1].isoformat()})
    db.commit()
    return Response(content, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="takings.csv"'})


@router.get("/clients")
def by_client(span: tuple = Depends(period), p: Principal = Depends(require("transactions.view")),
              db: Session = Depends(get_db)) -> dict:
    return _ok(reports.by_client(db, p.organization_id, *span))


@router.get("/failures")
def failures(span: tuple = Depends(period), p: Principal = Depends(require("transactions.view")),
             db: Session = Depends(get_db)) -> dict:
    return _ok(reports.failures(db, p.organization_id, *span))
