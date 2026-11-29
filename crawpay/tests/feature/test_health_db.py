"""The real application path (settings -> engine -> session dependency) against the development database."""
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.factory import create_app


def test_health_db_reports_reachable(engine):
    settings = get_settings().model_copy(update={"allowed_hosts": "testserver"})
    client = TestClient(create_app(settings, setup_logging=False))
    r = client.get("/health/db")
    assert r.status_code == 200 and r.json() == {"status": "ok", "database": "reachable"}
