"""Shared fixtures. Database tests run against a DEVELOPMENT database only and
are skipped (with the reason shown) when the database is not configured/reachable."""
import pytest
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings
from app.db.session import get_engine


@pytest.fixture(scope="session")
def engine():
    try:
        settings = get_settings()
    except ValidationError as exc:
        pytest.skip(f"database settings missing (.env / DB_* variables): {exc.error_count()} problem(s)")
    if settings.is_production or settings.payment_environment != "sandbox":
        pytest.skip("Database tests require a development or testing configuration.")
    eng = get_engine()
    try:
        with eng.connect():
            pass
    except SQLAlchemyError as exc:
        pytest.skip(f"database not reachable: {str(exc.__cause__ or exc)[:150]}")
    return eng


@pytest.fixture
def make_settings(tmp_path):
    """Build a Settings object that ignores .env, so tests are hermetic.
    Every field the tests rely on is set explicitly, so stray environment variables cannot change results."""

    def make(**overrides) -> Settings:
        values = dict(
            app_name="CrawPay",
            app_env="testing",
            payment_environment="sandbox",
            app_debug=False,
            app_url="http://testserver",
            allowed_hosts="testserver",
            assets_dir=tmp_path / "assets",
            log_level="INFO",
            log_to_file=False,
            log_path=tmp_path / "logs",
            db_host="127.0.0.1",
            db_port=3306,
            db_database="test_db",
            db_username="test_user",
            db_password="test-pass",
            db_migration_username=None,
            db_migration_password=None,
            csrf_key="test-only-csrf-key-0123456789abcdef",
            smtp_host="smtp.example.invalid",
            smtp_from="no-reply@example.invalid",
            smtp_security="starttls",
            support_email="support@example.invalid",
        )
        values.update(overrides)
        return Settings(_env_file=None, **values)

    return make
