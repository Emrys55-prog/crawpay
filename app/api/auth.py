from __future__ import annotations

import hashlib

import segno
from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.schemas import (ChangePasswordIn, LoginIn, MfaVerifyIn, PasswordIn, RecoveryCodesIn, RecoveryConfirmIn, RecoveryRequestIn,
                             SetupIn)
from app.api.security import (Principal, client_ip, current_user, pending_session, quiet_session,
                              same_origin, settings_of)
from app.core.config import Settings
from app.core.deps import get_encryption_service
from app.core.errors import AppError
from app.db.session import get_db
from app.services.auth import audit, mfa, passwords, rbac, sessions, throttle, tokens
from app.services.auth.db import one, rows, run
from app.services.organizations import recovery
from app.services.security.encryption import EncryptionService

router = APIRouter(prefix="/auth", tags=["auth"])
PUBLIC = (("POST", "/api/v1/auth/login"), ("POST", "/api/v1/auth/setup-password"),
          ("POST", "/api/v1/auth/recovery-request"), ("POST", "/api/v1/auth/recovery-confirm"))
BAD_LOGIN = AppError(401, "INVALID_CREDENTIALS", "Incorrect email or password.")


def _cookie(response: Response, settings: Settings, token: str) -> None:
    # No max_age: it goes when the browser closes. The server enforces the idle and absolute limits.
    response.set_cookie(settings.session_cookie_name, token, path="/", httponly=True,
                        secure=settings.is_production, samesite="strict")


def _encryption(request: Request) -> EncryptionService:
    return get_encryption_service()


def _ok(**data) -> dict:
    return {"success": True, "data": data}


def _session_info(settings: Settings, token: str, p_mfa_pending: bool, db: Session, user_id: int) -> dict:
    enrolled = mfa.enrolled(db, user_id)
    return {"csrf_token": sessions.csrf_token(settings, token), "mfa_pending": p_mfa_pending,
            "mfa_enrolled": enrolled,
            "mfa_enrolment_required": settings.mfa_required and not enrolled and rbac.requires_mfa(db, user_id)}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, tasks: BackgroundTasks,
          db: Session = Depends(get_db), _=Depends(same_origin)) -> dict:
    settings, ip = settings_of(request), client_ip(request)
    email = body.email.strip().lower()
    attempt = throttle.begin_attempt(db, email, ip)
    user = one(db, f"SELECT u.id, u.organization_id, u.password_hash, u.status, {rbac.MAY_SIGN_IN_SQL} AS may_sign_in"
                   " FROM users u LEFT JOIN organizations o ON o.id = u.organization_id WHERE u.email = :e", e=email)
    service = passwords.password_service(settings)
    matches, new_hash = service.verify(body.password, user["password_hash"] if user else None)
    allowed = bool(user) and user["status"] == "active" and bool(user["may_sign_in"])
    if not (matches and allowed):
        audit.record(db, "login.failed", user_id=user["id"] if user else None,
                     organization_id=user["organization_id"] if user else None, ip=ip)
        db.commit()
        raise BAD_LOGIN
    throttle.mark_success(db, attempt)
    if new_hash:
        run(db, "UPDATE users SET password_hash = :h WHERE id = :u", h=new_hash, u=user["id"])
    old = request.cookies.get(settings.session_cookie_name)
    if old:
        run(db, "DELETE FROM sessions WHERE id = :i", i=sessions.digest(old))  # never reuse a pre-login token
    needs = mfa.enrolled(db, user["id"]) or (settings.mfa_required and rbac.requires_mfa(db, user["id"]))
    token = sessions.create(db, settings, user["id"], ip=ip, user_agent=request.headers.get("user-agent", ""),
                            pending=needs)
    run(db, "UPDATE users SET last_login_at = NOW() WHERE id = :u", u=user["id"])
    notices = []
    if not needs:  # a complete sign-in proves the account is not locked out
        notices = recovery.cancel_for_user(db, settings, user["id"])
    audit.record(db, "login.succeeded", user_id=user["id"], organization_id=user["organization_id"], ip=ip)
    info = _session_info(settings, token, needs, db, user["id"])
    db.commit()
    tasks.add_task(request.app.state.mailer.send_all, notices)
    _cookie(response, settings, token)
    return _ok(**info)


@router.post("/logout")
def logout(request: Request, response: Response, p: Principal = Depends(pending_session),
           db: Session = Depends(get_db)) -> dict:
    sessions.revoke(db, p.session_id)
    audit.record(db, "logout", user_id=p.user_id, organization_id=p.organization_id, ip=client_ip(request))
    db.commit()
    response.delete_cookie(settings_of(request).session_cookie_name, path="/")
    return _ok()


@router.get("/session-time")
def session_time(request: Request, row=Depends(quiet_session)) -> dict:
    """Seconds left before sign-out. Asking does NOT count as activity."""
    settings = settings_of(request)
    idle_left = sessions.idle_seconds(settings, row["organization_id"]) - row["idle"]
    return _ok(seconds_left=max(0, min(idle_left, row["absolute_left"])), absolute_left=max(0, row["absolute_left"]))


def _handle(session_id: str) -> str:
    """Names a session on screen without giving out what is stored for it."""
    return hashlib.sha256(("handle:" + session_id).encode()).hexdigest()[:16]


def _own_sessions(db: Session, settings: Settings, p: Principal) -> list[dict]:
    return rows(db, "SELECT id, ip_address, user_agent, created_at, last_activity FROM sessions"
                    " WHERE user_id = :u AND expires_at > NOW() AND last_activity > NOW() - INTERVAL :s SECOND"
                    " ORDER BY last_activity DESC", u=p.user_id,
                s=sessions.idle_seconds(settings, p.organization_id))


@router.get("/sessions")
def my_sessions(request: Request, p: Principal = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return _ok(items=[{"id": _handle(r["id"]), "current": r["id"] == p.session_id, "ip_address": r["ip_address"],
                       "user_agent": r["user_agent"], "created_at": r["created_at"].isoformat() + "Z",
                       "last_activity": r["last_activity"].isoformat() + "Z"}
                      for r in _own_sessions(db, settings_of(request), p)])


@router.post("/sessions/revoke-others")
def revoke_others(request: Request, p: Principal = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    others = [r["id"] for r in _own_sessions(db, settings_of(request), p) if r["id"] != p.session_id]
    for session_id in others:
        sessions.revoke(db, session_id)
    audit.record(db, "session.revoked", user_id=p.user_id, organization_id=p.organization_id,
                 ip=client_ip(request), details={"count": len(others)})
    db.commit()
    return _ok(revoked=len(others))


@router.delete("/sessions/{handle}")
def revoke_session(handle: str, request: Request, p: Principal = Depends(current_user),
                   db: Session = Depends(get_db)) -> dict:
    for row in _own_sessions(db, settings_of(request), p):  # only ever this user's
        if _handle(row["id"]) == handle and row["id"] != p.session_id:
            sessions.revoke(db, row["id"])
            audit.record(db, "session.revoked", user_id=p.user_id, organization_id=p.organization_id,
                         ip=client_ip(request), details={"count": 1})
            db.commit()
            return _ok(revoked=1)
    raise AppError(404, "NOT_FOUND", "No such session. Use Sign out to end this one.")


@router.get("/me")
def me(request: Request, p: Principal = Depends(pending_session), db: Session = Depends(get_db)) -> dict:
    settings = settings_of(request)
    info = _session_info(settings, p.token, p.mfa_pending, db, p.user_id)
    info["environment"] = settings.payment_environment
    info["simulation_available"] = not settings.is_production and settings.payment_environment == "sandbox"
    info["support_email"] = settings.support_email or None
    info["api_docs_url"] = "/docs" if not settings.is_production else None
    org = (one(db, "SELECT name FROM organizations WHERE id = :o", o=p.organization_id)
           if p.organization_id is not None and not p.mfa_pending else None)
    role_names = (rows(db, "SELECT r.name FROM user_roles ur JOIN roles r ON r.id = ur.role_id"
                       " WHERE ur.user_id = :u AND r.organization_id <=> :o ORDER BY r.name",
                       u=p.user_id, o=p.organization_id) if not p.mfa_pending else [])
    return _ok(user={"id": p.user_id, "name": p.name, "email": p.email, "organization_id": p.organization_id,
                     "organization_name": org["name"] if org else None, "roles": [r["name"] for r in role_names]},
               permissions=sorted(p.permissions), **info)


def _check_current(db: Session, request: Request, p: Principal, password: str) -> None:
    """Re-checks the logged-in user's password, throttled like a login."""
    attempt = throttle.begin_attempt(db, f"pw:{p.user_id}", client_ip(request))
    stored = one(db, "SELECT password_hash FROM users WHERE id = :u", u=p.user_id)["password_hash"]
    ok, _ = passwords.password_service(settings_of(request)).verify(password, stored)
    if not ok:
        audit.record(db, "password.check_failed", user_id=p.user_id, organization_id=p.organization_id,
                     ip=client_ip(request))
        db.commit()
        raise AppError(401, "INVALID_CREDENTIALS", "Incorrect password.")
    throttle.mark_success(db, attempt)


@router.post("/confirm-password")
def confirm_password(body: PasswordIn, request: Request, p: Principal = Depends(current_user),
                     db: Session = Depends(get_db)) -> dict:
    _check_current(db, request, p, body.password)
    run(db, "UPDATE sessions SET password_confirmed_at = NOW() WHERE id = :i", i=p.session_id)
    db.commit()
    return _ok()


@router.post("/change-password")
def change_password(body: ChangePasswordIn, request: Request, response: Response,
                    p: Principal = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    settings = settings_of(request)
    _check_current(db, request, p, body.current_password)
    passwords.check_policy(body.new_password, p.email, p.name)
    if body.new_password == body.current_password:
        raise AppError(422, "WEAK_PASSWORD", "Choose a password you have not used just now.")
    run(db, "UPDATE users SET password_hash = :h, password_changed_at = NOW() WHERE id = :u",
        h=passwords.password_service(settings).hash(body.new_password), u=p.user_id)
    sessions.revoke_user(db, p.user_id)
    token = sessions.create(db, settings, p.user_id, ip=client_ip(request),
                            user_agent=request.headers.get("user-agent", ""), pending=False, mfa_verified=True)
    audit.record(db, "password.changed", user_id=p.user_id, organization_id=p.organization_id, ip=client_ip(request))
    db.commit()
    _cookie(response, settings, token)
    return _ok(csrf_token=sessions.csrf_token(settings, token))


@router.post("/setup-password")
def setup_password(body: SetupIn, request: Request, db: Session = Depends(get_db), _=Depends(same_origin)) -> dict:
    """Completes a setup or reset link. The link is spent only when the new password is acceptable."""
    row = tokens.peek(db, body.token)
    passwords.check_policy(body.password, row["email"], row["name"])
    tokens.consume(db, row["id"])
    if row["purpose"] == "recovery":  # only now, when the link is actually used
        mfa.remove(db, row["user_id"])
    run(db, "UPDATE users SET password_hash = :h, password_changed_at = NOW() WHERE id = :u",
        h=passwords.password_service(settings_of(request)).hash(body.password), u=row["user_id"])
    sessions.revoke_user(db, row["user_id"])
    audit.record(db, "password.set_via_link", user_id=row["user_id"], organization_id=row["organization_id"],
                 ip=client_ip(request))
    db.commit()
    return _ok()


@router.post("/mfa/enrol")
def mfa_enrol(request: Request, p: Principal = Depends(pending_session), db: Session = Depends(get_db)) -> dict:
    settings = settings_of(request)
    secret, uri = mfa.enrol(db, _encryption(request), p.user_id, p.email, settings.app_name)
    db.commit()
    qr = segno.make(uri, error="m").svg_data_uri(scale=4, border=2, light="#fff")  # drawn here, sent nowhere
    return _ok(secret=secret, otpauth_uri=uri, qr=qr)


@router.post("/mfa/verify")
def mfa_verify(body: MfaVerifyIn, request: Request, response: Response, tasks: BackgroundTasks,
               p: Principal = Depends(pending_session), db: Session = Depends(get_db)) -> dict:
    settings, ip = settings_of(request), client_ip(request)
    if (body.code is None) == (body.recovery_code is None):
        raise AppError(422, "VALIDATION_ERROR", "Send either a code or a recovery code.")
    state = mfa.state(db, p.user_id)
    if state is None:
        raise AppError(409, "MFA_NOT_ENROLLED", "Start enrolment first.")
    first_time = state["confirmed_at"] is None
    if first_time and body.code is None:
        raise AppError(422, "VALIDATION_ERROR", "Confirm enrolment with a code from your app.")
    attempt = throttle.begin_attempt(db, f"mfa:{p.user_id}", ip)
    ok = (mfa.verify_code(db, _encryption(request), p.user_id, body.code) if body.code
          else mfa.use_recovery_code(db, p.user_id, body.recovery_code))
    if not ok:
        audit.record(db, "mfa.failed", user_id=p.user_id, organization_id=p.organization_id, ip=ip)
        db.commit()
        raise AppError(401, "INVALID_CODE", "That code is not valid.")
    throttle.mark_success(db, attempt)
    codes = mfa.confirm(db, p.user_id) if first_time else None
    notices = recovery.cancel_for_user(db, settings, p.user_id)
    token = p.token
    if p.mfa_pending:  # new token once the second factor is proven
        sessions.revoke(db, p.session_id)
        token = sessions.create(db, settings, p.user_id, ip=ip, user_agent=request.headers.get("user-agent", ""),
                                pending=False, mfa_verified=True)
        _cookie(response, settings, token)
    else:
        run(db, "UPDATE sessions SET mfa_verified_at = NOW() WHERE id = :i", i=p.session_id)
    audit.record(db, "mfa.enrolled" if first_time else "mfa.verified", user_id=p.user_id,
                 organization_id=p.organization_id, ip=ip)
    db.commit()
    tasks.add_task(request.app.state.mailer.send_all, notices)
    return _ok(csrf_token=sessions.csrf_token(settings, token), recovery_codes=codes)


@router.post("/mfa/recovery-codes")
def regenerate_recovery_codes(body: RecoveryCodesIn, request: Request, p: Principal = Depends(current_user),
                              db: Session = Depends(get_db)) -> dict:
    if not mfa.enrolled(db, p.user_id):
        raise AppError(409, "MFA_NOT_ENROLLED", "Set up an authenticator first.")
    _check_current(db, request, p, body.password)
    ip = client_ip(request)
    attempt = throttle.begin_attempt(db, f"mfa:{p.user_id}", ip)
    if not mfa.verify_code(db, _encryption(request), p.user_id, body.code):
        audit.record(db, "mfa.failed", user_id=p.user_id, organization_id=p.organization_id, ip=ip)
        db.commit()
        raise AppError(401, "INVALID_CODE", "Enter a fresh authenticator code.")
    throttle.mark_success(db, attempt)
    codes = mfa.new_recovery_codes(db, p.user_id)
    audit.record(db, "mfa.recovery_codes_regenerated", user_id=p.user_id, organization_id=p.organization_id, ip=ip)
    db.commit()
    return _ok(recovery_codes=codes)


@router.post("/recovery-request", status_code=202)
def recovery_request(body: RecoveryRequestIn, request: Request, tasks: BackgroundTasks,
                     db: Session = Depends(get_db), _=Depends(same_origin)) -> dict:
    """Same answer and same work before answering, whether or not the account exists."""
    email = body.email.strip().lower()
    throttle.begin_attempt(db, "rec:" + sessions.digest(email), client_ip(request))
    tasks.add_task(recovery.start, settings_of(request), request.app.state.mailer, email, client_ip(request))
    return _ok(message="If that account can be recovered, we have sent it an email.")


@router.post("/recovery-confirm")
def recovery_confirm(body: RecoveryConfirmIn, request: Request, tasks: BackgroundTasks,
                     db: Session = Depends(get_db), _=Depends(same_origin)) -> dict:
    notices = recovery.confirm(db, settings_of(request), body.token, client_ip(request))
    db.commit()
    tasks.add_task(request.app.state.mailer.send_all, notices)
    return _ok()
