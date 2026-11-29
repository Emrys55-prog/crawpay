import pytest
from fastapi.testclient import TestClient

from app.factory import create_app


@pytest.fixture
def assets(tmp_path):
    d = tmp_path / "assets"
    d.mkdir()
    (d / "site.webmanifest").write_text('{"name": "CrawPay"}')
    (d / "favicon.ico").write_bytes(b"\x00\x00\x01\x00")
    (d / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    (d / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("TOP-SECRET")   # sits next to, not inside, the assets folder
    return d


def _client(make_settings, **kw):
    return TestClient(create_app(make_settings(**kw), setup_logging=False))


def test_assets_are_served_with_correct_types_and_caching(make_settings, assets):
    c = _client(make_settings, assets_dir=assets)
    manifest = c.get("/assets/site.webmanifest")
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    assert c.get("/assets/logo.svg").headers["content-type"].startswith("image/svg+xml")
    assert c.get("/assets/app.js").headers["content-type"].startswith("text/javascript")
    assert manifest.headers["Cache-Control"] == "no-cache"          # development: always revalidate
    assert manifest.headers["X-Content-Type-Options"] == "nosniff"


def test_assets_are_cached_in_production(make_settings, assets):
    settings = make_settings(app_env="production", app_url="https://pay.example.com", allowed_hosts="pay.example.com", db_password="x", assets_dir=assets)
    c = TestClient(create_app(settings, setup_logging=False), base_url="https://pay.example.com")
    assert c.get("/assets/logo.svg").headers["Cache-Control"] == "public, max-age=3600"


@pytest.mark.parametrize("path", ["/assets/../secret.txt", "/assets/%2e%2e/secret.txt", "/assets/..%2fsecret.txt", "/assets//etc/passwd"])
def test_path_traversal_is_blocked(make_settings, assets, path):
    r = _client(make_settings, assets_dir=assets).get(path)
    assert r.status_code in (400, 404) and "TOP-SECRET" not in r.text


def test_directory_listing_is_not_available(make_settings, assets):
    assert _client(make_settings, assets_dir=assets).get("/assets/").status_code == 404


def test_favicon_is_served_from_the_root(make_settings, assets):
    r = _client(make_settings, assets_dir=assets).get("/favicon.ico")
    assert r.status_code == 200 and r.headers["content-type"] == "image/x-icon"


def test_missing_favicon_is_a_clean_404(make_settings, assets):
    (assets / "favicon.ico").unlink()
    r = _client(make_settings, assets_dir=assets).get("/favicon.ico")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_app_still_starts_when_the_assets_folder_is_missing(make_settings, tmp_path):
    c = _client(make_settings, assets_dir=tmp_path / "nope")
    assert c.get("/health").status_code == 200
    assert c.get("/assets/x.png").status_code == 404 and c.get("/favicon.ico").status_code == 404
