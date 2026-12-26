"""Routes called by merchants' own servers. The merchant's API key decides the organization and environment."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.schemas import StkPushIn
from app.api.security import require_merchant, settings_of
from app.core.deps import get_encryption_service
from app.core.errors import AppError, error_body
from app.db.session import get_db
from app.services.clients.authentication import Merchant
from app.services.payments import stk
from app.services.security.encryption import EncryptionError, EncryptionService

router = APIRouter(prefix="/merchant", tags=["merchant API"])


def _encryption() -> EncryptionService:
    try:
        return get_encryption_service()
    except EncryptionError:
        raise AppError(503, "PAYMENTS_NOT_CONFIGURED", "Payments are not available right now.") from None


@router.get("/me")
def me(merchant: Merchant = Depends(require_merchant)) -> dict:
    """Lets a developer check a key before taking payments."""
    return {"success": True, "data": {"name": merchant.name, "environment": merchant.environment}}


@router.post("/stk/push", status_code=202)
def stk_push(body: StkPushIn, request: Request,
             idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
             merchant: Merchant = Depends(require_merchant), db: Session = Depends(get_db),
             encryption: EncryptionService = Depends(_encryption)) -> JSONResponse:
    data = stk.PushInput(stk.normalise_phone(body.phone), body.amount, body.merchant_reference,
                         body.account_reference, body.description)
    row, customer_busy = stk.initiate(db, settings_of(request), request.app.state.daraja, encryption,
                                      merchant, idempotency_key, data)
    if row["status"] == "FAILED":
        code, message = (("CUSTOMER_BUSY", "The customer already has an M-Pesa prompt open. Try again shortly.")
                         if customer_busy else
                         ("STK_PUSH_FAILED", "The payment prompt was not sent."))
        return JSONResponse({**error_body(code, message), "data": stk.public(row)}, status_code=502)
    message = ("The outcome is not yet known. Do not send this payment again under a new key."
               if row["status"] == "UNKNOWN" else
               "STK Push request accepted. This does not mean the customer has paid.")
    return JSONResponse({"success": True, "message": message, "data": stk.public(row)}, status_code=202)


@router.get("/stk/requests/{request_id}")
def stk_request(request_id: int, merchant: Merchant = Depends(require_merchant),
                db: Session = Depends(get_db)) -> dict:
    return {"success": True, "data": stk.public(stk.get(db, merchant, request_id))}
