from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.factory import create_app
from app.api import auth


def test_environment_indicator_and_cross_site_links(make_settings):
    sandbox = make_settings(live_app_url="https://live.example.com/")
    with TestClient(create_app(sandbox, setup_logging=False)) as client:
        page = client.get("/app")
        assert "font-src 'self'" in page.headers["content-security-policy"]
        assert 'href="https://live.example.com/app"' in page.text
        assert 'class="environment-corner"' in page.text and "SANDBOX" in page.text

    live = make_settings(payment_environment="production", sandbox_app_url="https://sandbox.example.com")
    with TestClient(create_app(live, setup_logging=False)) as client:
        page = client.get("/go-live")
        assert "LIVE" in page.text and 'href="https://sandbox.example.com/app"' in page.text
        assert "/assets/crawpay-pillar.svg" in page.text


@pytest.mark.parametrize("url", ["javascript:alert(1)", "http://localhost.evil.example", "https://user@host.example",
                                "https://host.example/?next=other", "https://host.example/#fragment"])
def test_environment_links_reject_unsafe_urls(make_settings, url):
    for key in ("live_app_url", "sandbox_app_url"):
        with pytest.raises(ValidationError):
            make_settings(**{key: url})


def test_local_brand_assets_are_valid():
    assets = Path(__file__).resolve().parents[2] / "public" / "assets"
    ElementTree.parse(assets / "crawpay-pillar.svg")
    for icon in (assets / "lucide").glob("*.svg"):
        ElementTree.parse(icon)
    assert (assets / "fonts" / "InterVariable.woff2").read_bytes()[:4] == b"wOF2"


def test_receipt_shell_uses_local_script_and_csp(make_settings):
    with TestClient(create_app(make_settings(), setup_logging=False)) as client:
        response = client.get("/payment-receipt/12")
        assert response.status_code == 200
        assert "/assets/receipt.js" in response.text
        assert 'id="receipt-view"' in response.text
        assert "script-src 'self'" in response.headers["content-security-policy"]
        assert client.get("/payment-receipt/not-an-id").status_code == 422


def test_me_only_reads_the_current_organization(monkeypatch):
    monkeypatch.setattr(auth, "settings_of", lambda request: SimpleNamespace(payment_environment="sandbox", is_production=False,
                                                                            support_email=""))
    monkeypatch.setattr(auth, "_session_info", lambda *args: {})
    calls = []

    def lookup(db, sql, **params):
        calls.append(params)
        return {"name": "Merchant"}

    monkeypatch.setattr(auth, "one", lookup)
    role_calls = []
    def role_lookup(db, sql, **params):
        role_calls.append(params)
        return [{"name": "Client Admin"}]
    monkeypatch.setattr(auth, "rows", role_lookup)
    principal = SimpleNamespace(user_id=1, organization_id=42, name="User", email="user@example.invalid",
                                token="test", mfa_pending=False, permissions=[])
    assert auth.me(None, principal, None)["data"]["user"]["organization_name"] == "Merchant"
    assert calls == [{"o": 42}]
    assert role_calls == [{"u": 1, "o": 42}]
    calls.clear()
    role_calls.clear()
    principal.organization_id = None
    assert auth.me(None, principal, None)["data"]["user"]["organization_name"] is None
    principal.organization_id = 42
    principal.mfa_pending = True
    assert auth.me(None, principal, None)["data"]["user"]["organization_name"] is None
    assert not calls
    assert role_calls == [{"u": 1, "o": None}]
