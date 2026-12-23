"""Database engine and per-request session."""
from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    settings = get_settings()
    return create_engine(
        settings.database_url,
        echo=False,  # never echo SQL: statements and parameters can contain secrets
        pool_pre_ping=True,   # drop dead connections instead of failing a request
        pool_recycle=1800,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        connect_args={
            "connect_timeout": settings.db_connect_timeout,
            "read_timeout": settings.db_read_timeout,
            "write_timeout": settings.db_read_timeout,
            # Every timestamp is stored and compared in UTC.
            "init_command": "SET time_zone = '+00:00'",
        },
    )


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request.

    The session is closed afterwards, which rolls back anything the route did not
    commit. Services never commit; the route (the unit of work) decides.
    """
    session = _session_factory()()
    try:
        yield session
    finally:
        session.close()


def check_database(session: Session) -> None:
    """Raises if the database cannot answer a trivial query."""
    session.execute(text("SELECT 1"))
