import pyotp
import time

from tests.auth.conftest import PW, Client, login


def _enrol(c):
    secret = c.post("/auth/mfa/enrol").json()["data"]["secret"]
    return secret, c.post("/auth/mfa/verify", {"code": pyotp.TOTP(secret).now()})


def test_administrators_are_held_at_the_second_factor_until_they_enrol(mfa_app, org):
    c = login(mfa_app, org.admin)
    me = c.get("/auth/me").json()["data"]
    assert me["mfa_pending"] and me["mfa_enrolment_required"] and me["permissions"] == []
    r = c.get("/users")
    assert r.status_code == 403 and r.json()["error"]["code"] == "MFA_REQUIRED"


def test_enrolment_confirms_with_a_code_issues_recovery_codes_and_rotates_the_token(mfa_app, org, world):
    c = login(mfa_app, org.admin)
    before = c.http.cookies["crawpay_sandbox_session"]
    secret, r = _enrol(c)
    assert r.status_code == 200
    codes = r.json()["data"]["recovery_codes"]
    assert len(codes) == 10 and len(set(codes)) == 10 and all(len(x) == 32 for x in codes)
    assert c.http.cookies["crawpay_sandbox_session"] != before
    c.csrf = r.json()["data"]["csrf_token"]
    assert c.get("/users").status_code == 200
    stored = world.sql("SELECT totp_secret_enc FROM user_mfa WHERE user_id = :u", u=org.admin.id).scalar()
    assert secret not in stored
    assert world.sql("SELECT COUNT(*) FROM mfa_recovery_codes WHERE user_id = :u", u=org.admin.id).scalar() == 10
    assert all(code not in str(world.sql("SELECT code_hash FROM mfa_recovery_codes WHERE user_id = :u", u=org.admin.id).all()) for code in codes)


def test_a_code_cannot_be_used_twice_and_wrong_codes_are_throttled(mfa_app, org, world):
    c = login(mfa_app, org.admin)
    secret, _ = _enrol(c)
    code = pyotp.TOTP(secret).now()
    c = login(mfa_app, org.admin)
    assert c.post("/auth/mfa/verify", {"code": code}).status_code == 401   # same time step as enrolment
    world.sql("UPDATE user_mfa SET last_used_step = 0 WHERE user_id = :u", u=org.admin.id)
    codes = [c.post("/auth/mfa/verify", {"code": "000000"}).status_code for _ in range(7)]
    assert codes[:4] == [401] * 4 and codes[4:] == [429, 429, 429]  # the replay above was the first failure
    assert c.post("/auth/mfa/verify", {"code": code}).status_code == 429


def test_recovery_codes_work_once(mfa_app, org, world):
    c = login(mfa_app, org.admin)
    _, r = _enrol(c)
    code = r.json()["data"]["recovery_codes"][0]
    c = login(mfa_app, org.admin)
    assert c.post("/auth/mfa/verify", {"recovery_code": code}).status_code == 200
    c = login(mfa_app, org.admin)
    assert c.post("/auth/mfa/verify", {"recovery_code": code}).status_code == 401


def test_regeneration_requires_password_and_fresh_totp_and_revokes_old_codes(mfa_app, org):
    c = login(mfa_app, org.admin)
    secret, enrolled = _enrol(c)
    c.csrf = enrolled.json()["data"]["csrf_token"]
    old_code = enrolled.json()["data"]["recovery_codes"][0]
    totp = pyotp.TOTP(secret)
    fresh = totp.at(time.time() + 30)
    assert c.post("/auth/mfa/recovery-codes", {"password": "wrong", "code": fresh}).status_code == 401
    assert c.post("/auth/mfa/recovery-codes", {"password": PW, "code": totp.now()}).status_code == 401
    result = c.post("/auth/mfa/recovery-codes", {"password": PW, "code": fresh})
    assert result.status_code == 200
    codes = result.json()["data"]["recovery_codes"]
    assert len(codes) == 10 and old_code not in codes
    pending = login(mfa_app, org.admin)
    assert pending.post("/auth/mfa/verify", {"recovery_code": old_code}).status_code == 401
    assert pending.post("/auth/mfa/verify", {"recovery_code": codes[0]}).status_code == 200


def test_either_a_code_or_a_recovery_code_not_both_or_neither(mfa_app, org):
    c = login(mfa_app, org.admin)
    c.post("/auth/mfa/enrol")
    assert c.post("/auth/mfa/verify", {}).status_code == 422
    assert c.post("/auth/mfa/verify", {"code": "123456", "recovery_code": "a" * 32}).status_code == 422


def test_a_half_finished_login_expires_quickly(mfa_app, org, world):
    login(mfa_app, org.admin)
    assert world.sql("SELECT TIMESTAMPDIFF(SECOND, NOW(), expires_at) FROM sessions WHERE user_id = :u", u=org.admin.id).scalar() <= 600


def test_enrolling_cannot_be_redone_over_a_confirmed_factor(mfa_app, org):
    c = login(mfa_app, org.admin)
    _enrol(c)
    c = login(mfa_app, org.admin)
    assert c.post("/auth/mfa/enrol").status_code == 409


def test_an_admin_can_reset_someone_elses_factor(app, mfa_app, org, world):
    viewer = login(mfa_app, org.viewer)
    _enrol(viewer)                                   # optional for viewers, but once enrolled it is enforced
    again = Client(mfa_app)
    assert again.login(org.viewer.email).json()["data"]["mfa_pending"] is True
    admin = login(app, org.admin)                    # the plain app does not hold admins at the second factor
    assert admin.post(f"/users/{org.viewer.id}/reset-mfa").status_code == 200
    assert world.sql("SELECT COUNT(*) FROM user_mfa WHERE user_id = :u", u=org.viewer.id).scalar() == 0
    assert Client(mfa_app).login(org.viewer.email).json()["data"]["mfa_pending"] is False


def test_platform_users_always_need_the_second_factor(mfa_app, world):
    root = world.mkuser(None)
    assert Client(mfa_app).login(root.email).json()["data"]["mfa_pending"] is True
