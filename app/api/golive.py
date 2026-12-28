"""Moving from sandbox to live. Nothing is copied: the organization asks for a new account on the live site."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.api.schemas import LiveRequestIn
from app.api.security import client_ip, same_origin, settings_of
from app.core.errors import AppError
from app.db.session import get_db
from app.services.organizations import live_requests

router = APIRouter()
api = APIRouter(tags=["live accounts"])

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Request a live account</title></head>
<body><main><h1>Request a live account</h1>
<form id="form">
<p><label>Organization name<br><input name="organization_name" required maxlength="150"></label></p>
<p><label>Organization email<br><input name="contact_email" type="email" required maxlength="190"></label></p>
<p><label>Organization phone (optional)<br><input name="contact_phone" type="tel" maxlength="20"></label></p>
<p><label>Administrator name<br><input name="admin_name" required maxlength="150"></label></p>
<p><label>Administrator email<br><input name="admin_email" type="email" required maxlength="190"></label></p>
<p><button type="submit">Send request</button></p>
</form>
<p id="status" role="status"></p></main>
<script src="/assets/golive.js"></script></body></html>"""

_HEADERS = {"Content-Security-Policy": "default-src 'none'; script-src 'self'; connect-src 'self'; "
                                       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"}


def _live_only(request: Request) -> None:
    if settings_of(request).payment_environment != "production":
        raise AppError(404, "NOT_FOUND", "Not Found")


@router.get("/upgrade", include_in_schema=False)
def upgrade(request: Request) -> RedirectResponse:
    """Sandbox only: the "Upgrade to live" link."""
    settings = settings_of(request)
    if settings.payment_environment != "sandbox" or not settings.live_app_url:
        raise AppError(404, "NOT_FOUND", "Not Found")
    return RedirectResponse(settings.live_app_url.rstrip("/") + "/go-live", status_code=302)


@router.get("/go-live", include_in_schema=False)
def go_live_page(request: Request) -> HTMLResponse:
    _live_only(request)
    return HTMLResponse(_PAGE, headers=_HEADERS)


@api.post("/live-requests", status_code=202, dependencies=[Depends(_live_only), Depends(same_origin)])
def request_live_account(body: LiveRequestIn, request: Request, db: Session = Depends(get_db)) -> dict:
    live_requests.submit(db, body.model_dump(), client_ip(request))
    db.commit()
    return {"success": True, "message": "Request received. You will get an email once it is reviewed."}
