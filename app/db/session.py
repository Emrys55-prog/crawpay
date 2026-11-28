"""Database engine and per-request session."""
from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,   # drop dead connections instead of failing a request
        pool_recycle=1800,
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
