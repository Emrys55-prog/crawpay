from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.api import auth
from app.api.schemas import RecoveryCodesIn
from app.core.errors import AppError


def test_regeneration_requires_a_fresh_factor_before_replacing_codes(monkeypatch):
    principal = SimpleNamespace(user_id=7, organization_id=2)
    db = Mock()
    request = Mock()
    check_password = Mock()
    replace_codes = Mock(return_value=["new-code"])
    monkeypatch.setattr(auth, "_check_current", check_password)
    monkeypatch.setattr(auth, "client_ip", lambda _: "test")
    monkeypatch.setattr(auth, "_encryption", lambda _: object())
    monkeypatch.setattr(auth.mfa, "enrolled", lambda *_: True)
    monkeypatch.setattr(auth.mfa, "new_recovery_codes", replace_codes)
    monkeypatch.setattr(auth.throttle, "begin_attempt", Mock())
    monkeypatch.setattr(auth.throttle, "mark_success", Mock())
    monkeypatch.setattr(auth.audit, "record", Mock())
    monkeypatch.setattr(auth.mfa, "verify_code", lambda *_: False)
    body = RecoveryCodesIn(password="test password", code="123456")
    with pytest.raises(AppError) as error:
        auth.regenerate_recovery_codes(body, request, principal, db)
    assert error.value.code == "INVALID_CODE"
    replace_codes.assert_not_called()
    check_password.assert_called_once()

    monkeypatch.setattr(auth.mfa, "verify_code", lambda *_: True)
    result = auth.regenerate_recovery_codes(body, request, principal, db)
    assert result["data"]["recovery_codes"] == ["new-code"]
    replace_codes.assert_called_once_with(db, principal.user_id)
