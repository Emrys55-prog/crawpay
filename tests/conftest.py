"""Shared fixtures. Database tests run against a DEVELOPMENT database only and
are skipped (with the reason shown) when the database is not configured/reachable."""
import pytest
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.db.session import get_engine


@pytest.fixture(scope="session")
def engine():
    try:
        get_settings()
    except ValidationError as exc:
        pytest.skip(f"database settings missing (.env / DB_* variables): {exc.error_count()} problem(s)")
    eng = get_engine()
    try:
        with eng.connect():
            pass
    except SQLAlchemyError as exc:
        pytest.skip(f"database not reachable: {str(exc.__cause__ or exc)[:150]}")
    return eng
