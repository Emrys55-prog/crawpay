from fastapi import APIRouter, Depends
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
import logging

from app.core.errors import AppError
from app.db.session import check_database, get_db

logger = logging.getLogger("app.health")
router = APIRouter(tags=["health"])


@router.api_route("/health", methods=["GET", "HEAD"])
def health() -> dict[str, str]:
    """Liveness: the process is up and serving requests."""
    return {"status": "ok"}


@router.api_route("/health/db", methods=["GET", "HEAD"])
def health_db(db: Session = Depends(get_db)) -> dict[str, str]:
    """Readiness: the database answers. The reason for a failure goes to the log, never to the client."""
    try:
        check_database(db)
    except SQLAlchemyError:
        logger.exception("Database health check failed")
        raise AppError(503, "DATABASE_UNAVAILABLE", "The database is not reachable.") from None
    return {"status": "ok", "database": "reachable"}
