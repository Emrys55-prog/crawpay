"""Request-level protection. Every non-public route depends on one of the functions here."""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError
from app.db.session import get_db
from app.services.auth import audit, mfa, rbac, sessions
from app.services.clients import authentication

REAUTH_SECONDS = 600
_SAFE = {"GET", "HEAD", "OPTIONS"}


def settings_of(request: Request) -> Settings:
    return request.app.state.settings


def client_ip(request: Request) -> str:
    # Behind a proxy, run uvicorn with --forwarded-allow-ips set to that proxy only.
    return (request.client.host if request.client else "unknown")[:45]


def same_origin(request: Request) -> None:
    """CSRF layer 1, and the JSON-only rule. A sibling subdomain is 'same-site', which is not enough."""
    if request.method in _SAFE:
        return
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        ok = site == "same-origin"
    else:
        app_url = urlsplit(settings_of(request).app_url)
        ok = request.headers.get("origin") == f"{app_url.scheme}://{app_url.netloc}"
    if not ok:
        raise AppError(403, "CSRF_REFUSED", "Cross-origin request refused.")
    has_body = request.headers.get("content-length", "0") != "0" or "transfer-encoding" in request.headers
    if has_body and request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise AppError(415, "UNSUPPORTED_MEDIA_TYPE", "Send JSON.")


@dataclass(frozen=True)
class Principal:
    user_id: int
    organization_id: int | None
    name: str
    email: str
    session_id: str
    token: str
    permissions: frozenset[str]
    mfa_pending: bool
    mfa_enrolled: bool
    confirmed_age: int | None


def pending_session(request: Request, db: Session = Depends(get_db), _=Depends(same_origin)) -> Principal:
    """A valid login, possibly still waiting for the second factor. Only for auth routes."""
    settings = settings_of(request)
    token = request.cookies.get(settings.session_cookie_name)
    row = sessions.load(db, settings, token) if token else None
    if row is None:
        raise AppError(401, "UNAUTHENTICATED", "Log in to continue.")
    if request.method not in _SAFE:
        import hmac
        expected = sessions.csrf_token(settings, token)
        if not hmac.compare_digest(request.headers.get("x-csrf-token", "").encode(), expected.encode()):
            raise AppError(403, "CSRF_REFUSED", "Missing or wrong CSRF token.")
    enrolled = mfa.enrolled(db, row["user_id"])
    needed = enrolled or (settings.mfa_required and rbac.requires_mfa(db, row["user_id"]))
    pending = needed and row["mfa_verified_at"] is None
    permissions = frozenset() if pending else rbac.permissions_of(db, row["user_id"])
    if row["org_status"] == "pending_deletion":
        permissions &= rbac.RESERVED  # nothing but cancel/restore until the organization is restored
    return Principal(
        user_id=row["user_id"], organization_id=row["organization_id"], name=row["name"], email=row["email"],
        session_id=row["session_id"], token=token, mfa_pending=pending, mfa_enrolled=enrolled,
        permissions=permissions,
        confirmed_age=row["confirmed_age"])


def quiet_session(request: Request, db: Session = Depends(get_db)):
    """A valid session, read without renewing it: for asking how long is left."""
    settings = settings_of(request)
    token = request.cookies.get(settings.session_cookie_name)
    row = sessions.load(db, settings, token, touch=False) if token else None
    if row is None:
        raise AppError(401, "UNAUTHENTICATED", "Log in to continue.")
    return row


def current_user(p: Principal = Depends(pending_session)) -> Principal:
    if p.mfa_pending:
        raise AppError(403, "MFA_REQUIRED", "Complete the second factor first.")
    return p


def deny(db: Session, request: Request, p: Principal, error: AppError) -> AppError:
    """Drops uncommitted work, then keeps an audit entry for the refusal."""
    db.rollback()
    route = request.scope.get("route")
    audit.record(db, "access.denied", user_id=p.user_id, organization_id=p.organization_id,
                 ip=client_ip(request), details={"code": error.code, "route": getattr(route, "path", None)})
    db.commit()
    return error


def _authorise(db: Session, request: Request, p: Principal, allowed: bool, recent: bool) -> Principal:
    if not allowed:
        raise deny(db, request, p, AppError(403, "FORBIDDEN", "You do not have permission to do this."))
    if recent and (p.confirmed_age is None or p.confirmed_age > REAUTH_SECONDS):
        raise AppError(403, "PASSWORD_CONFIRMATION_REQUIRED", "Confirm your password to continue.")
    return p


def require(permission: str, *, recent: bool = False):
    """Organization routes: a permission, a non-null organization and, optionally, a fresh password."""
    def dependency(request: Request, p: Principal = Depends(current_user), db: Session = Depends(get_db)) -> Principal:
        return _authorise(db, request, p, p.organization_id is not None and permission in p.permissions, recent)
    return dependency


def require_client_admin(permission: str, *, recent: bool = False):
    """Like require(), but the caller must also hold the built-in Client Admin role."""
    def dependency(request: Request, p: Principal = Depends(current_user), db: Session = Depends(get_db)) -> Principal:
        allowed = (p.organization_id is not None and permission in p.permissions
                   and rbac.is_administrator(db, p.user_id))
        return _authorise(db, request, p, allowed, recent)
    return dependency


def require_platform(permission: str, *, recent: bool = False):
    """Platform routes: a platform account (no organization) with the permission."""
    def dependency(request: Request, p: Principal = Depends(current_user), db: Session = Depends(get_db)) -> Principal:
        return _authorise(db, request, p, p.organization_id is None and permission in p.permissions, recent)
    return dependency


def require_merchant(request: Request, db: Session = Depends(get_db)) -> authentication.Merchant:
    """Merchant routes: an API key and secret. Session cookies play no part, so CSRF checks do not apply."""
    settings = settings_of(request)
    # Behind a proxy the scheme comes from X-Forwarded-Proto, trusted only from --forwarded-allow-ips.
    if settings.is_production and request.url.scheme != "https":
        raise AppError(403, "HTTPS_REQUIRED", "Use https. Rotate any secret that was sent without it.")
    return authentication.authenticate(db, request.headers.get("authorization"), client_ip(request),
                                       settings.app_name.replace('"', ""), settings.payment_environment)
