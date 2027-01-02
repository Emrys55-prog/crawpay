"""Payments for an organization's own users. There is deliberately no platform version of these routes."""
from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.merchant import _encryption
from app.api.schemas import DashboardPushIn, SimulationIn
from app.api.security import Principal, client_ip, deny, require, settings_of
from app.core.errors import AppError, error_body
from app.db.session import get_db
from app.services.auth import audit
from app.services.clients import registry
from app.services.clients.authentication import Merchant
from app.services.payments import dashboard, results, simulation, stk
from app.services.auth.db import one, run
from app.services.security.encryption import EncryptionService

router = APIRouter(prefix="/transactions", tags=["payments"])
Status = Literal["PENDING", "SUCCESS", "FAILED", "CANCELLED", "TIMEOUT"]


def _ok(data) -> dict:
    return {"success": True, "data": data}


def filters(status: Status | None = None, client_id: int | None = Query(None, ge=1),
            date_from: date | None = Query(None, ge=date(2000, 1, 1), le=date(2100, 1, 1)),
            date_to: date | None = Query(None, ge=date(2000, 1, 1), le=date(2100, 1, 1)),
            q: str | None = Query(None, min_length=1, max_length=100)) -> dict:
    return {"status": status, "client_id": client_id, "date_from": date_from, "date_to": date_to, "q": q}


@router.get("")
def list_transactions(f: dict = Depends(filters), page: int = Query(1, ge=1, le=100000),
                      per_page: int = Query(25, ge=1, le=100), newest: bool = True,
                      p: Principal = Depends(require("transactions.view")), db: Session = Depends(get_db)) -> dict:
    items, total = dashboard.search(db, p.organization_id, page=page, per_page=per_page, newest=newest, **f)
    return _ok({"items": items, "total": total, "page": page, "per_page": per_page})


@router.get("/summary")
def summary(days: int = Query(7, ge=1, le=90), p: Principal = Depends(require("transactions.view")),
            db: Session = Depends(get_db)) -> dict:
    return _ok(dashboard.summary(db, p.organization_id, days))


@router.get("/attention")
def needs_attention(p: Principal = Depends(require("transactions.view")), db: Session = Depends(get_db)) -> dict:
    return _ok(dashboard.attention(db, p.organization_id, include_webhooks="clients.view" in p.permissions))


@router.get("/clients")
def filter_clients(p: Principal = Depends(require("transactions.view")), db: Session = Depends(get_db)) -> dict:
    """Names only, so that someone without clients.view can still filter and choose."""
    items, _ = registry.search(db, p.organization_id, status=None, environment=None, page=1, per_page=100)
    return _ok([{"id": c["id"], "name": c["name"], "status": c["status"]} for c in items])


@router.get("/export")
def export(request: Request, f: dict = Depends(filters),
           p: Principal = Depends(require("transactions.export", recent=True)),
           db: Session = Depends(get_db)) -> Response:
    content, count = dashboard.export_csv(db, p.organization_id, **f)
    audit.record(db, "transactions.exported", user_id=p.user_id, organization_id=p.organization_id,
                 ip=client_ip(request), details={"rows": count})
    db.commit()
    return Response(content, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="payments-{dashboard.today().isoformat()}.csv"'})


@router.post("/simulate", status_code=201)
def simulate_payment(body: SimulationIn, request: Request,
                     idempotency_key: str = Header(..., alias="Idempotency-Key", pattern=r"^[0-9a-f-]{36}$"),
                     p: Principal = Depends(require("payments.initiate")), db: Session = Depends(get_db)) -> dict:
    """Record a development sandbox payment without contacting M-Pesa."""
    settings = settings_of(request)
    if settings.is_production or settings.payment_environment != "sandbox":
        raise AppError(404, "NOT_FOUND", "Not found.")
    payment_id, created = simulation.successful(db, p.organization_id, body.client_id, body.amount,
                                               "dashboard-sim-" + idempotency_key)
    if created:
        audit.record(db, "payment.simulated", user_id=p.user_id, organization_id=p.organization_id,
                     resource_type="transaction", resource_id=payment_id, ip=client_ip(request),
                     details={"amount": body.amount, "client_id": body.client_id})
    db.commit()
    return _ok({"id": payment_id})


@router.post("", status_code=202)
def send_prompt(body: DashboardPushIn, request: Request,
                idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
                p: Principal = Depends(require("payments.initiate")), db: Session = Depends(get_db),
                encryption: EncryptionService = Depends(_encryption)) -> JSONResponse:
    """An STK prompt sent by a signed-in user, under one of the organization's clients."""
    client = registry.get(db, p.organization_id, body.client_id)  # 404 for another organization's
    if client["status"] != "active":
        raise AppError(409, "CLIENT_DISABLED", "Enable this client first.")
    merchant = Merchant(client["id"], p.organization_id, client["environment"], client["name"])
    data = stk.PushInput(stk.normalise_phone(body.phone), body.amount, "DASH-" + body.reference,
                         body.account_reference, "Payment")
    key = "dash-" + idempotency_key if idempotency_key else None
    row, busy = stk.initiate(db, settings_of(request), request.app.state.daraja, encryption, merchant, key, data)
    audit.record(db, "payment.initiated", user_id=p.user_id, organization_id=p.organization_id,
                 resource_type="stk_request", resource_id=row["id"], ip=client_ip(request),
                 details={"amount": body.amount, "client_id": client["id"]})
    db.commit()
    result = stk.public(row)
    if row["status"] == "FAILED":
        message = ("The customer already has an M-Pesa prompt open. Try again shortly." if busy
                   else "The payment prompt was not sent.")
        return JSONResponse({**error_body("STK_PUSH_FAILED", message), "data": result}, status_code=502)
    message = ("The outcome is not yet known. Do not send this payment again." if row["status"] == "UNKNOWN"
               else "Prompt sent. The customer has not paid yet.")
    return JSONResponse({"success": True, "message": message, "data": result}, status_code=202)


# Declared last, so that /summary, /clients and /export are not read as an ID.
@router.get("/{transaction_id}")
def get_transaction(transaction_id: int, p: Principal = Depends(require("transactions.view_details")),
                    db: Session = Depends(get_db)) -> dict:
    return _ok(dashboard.detail(db, p.organization_id, transaction_id))


@router.get("/{transaction_id}/deliveries")
def get_deliveries(transaction_id: int, request: Request, p: Principal = Depends(require("transactions.view_details")),
                   db: Session = Depends(get_db)) -> dict:
    if "clients.view" not in p.permissions:  # webhook history belongs to the client
        raise deny(db, request=request, p=p, error=AppError(403, "FORBIDDEN", "You do not have permission to do this."))
    return _ok(dashboard.deliveries(db, p.organization_id, transaction_id))


@router.get("/{transaction_id}/receipt")
def get_receipt(transaction_id: int, p: Principal = Depends(require("transactions.view_details")),
                db: Session = Depends(get_db)) -> dict:
    return _ok(dashboard.receipt(db, p.organization_id, transaction_id))


@router.post("/{transaction_id}/requery")
def request_requery(transaction_id: int, request: Request, p: Principal = Depends(require("payments.initiate")),
                    db: Session = Depends(get_db)) -> dict:
    if "transactions.view_details" not in p.permissions:
        raise deny(db, request=request, p=p, error=AppError(403, "FORBIDDEN", "You do not have permission to do this."))
    found = one(db, "SELECT stk_request_id FROM transactions WHERE id = :i AND organization_id = :o",
                i=transaction_id, o=p.organization_id)
    if not found:
        raise AppError(404, "NOT_FOUND", "Payment not found.")
    row = results.lock(db, found["stk_request_id"])
    if row["environment"] != settings_of(request).payment_environment or not results.open_to_change(row):
        raise AppError(409, "NOT_OPEN", "This payment cannot be queried again.")
    if not row["checkout_request_id"]:
        raise AppError(409, "NO_CHECKOUT_ID", "This payment has no checkout ID to query.")
    scheduled = one(db, "SELECT next_query_at FROM stk_requests WHERE id = :i", i=row["id"])["next_query_at"]
    if scheduled is None:
        run(db, "UPDATE stk_requests SET next_query_at = NOW() WHERE id = :i", i=row["id"])
    audit.record(db, "payment.requery_requested", user_id=p.user_id, organization_id=p.organization_id,
                 resource_type="transaction", resource_id=transaction_id, ip=client_ip(request))
    db.commit()
    return _ok({"already_scheduled": scheduled is not None})
