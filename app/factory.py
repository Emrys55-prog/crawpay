"""Application factory. Kept separate from app/main.py so tests can build apps with their own settings."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import __version__
from fastapi import APIRouter
from sqlalchemy.orm import Session

from app.api import (audit_log, auth, callbacks, clients, golive, merchant, organization, pages, platform, reports, roles,
                     transactions, users, webhooks)
from app.api.link import router as link_router
from app.api.health import router as health_router
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging_setup import configure_logging
from app.core.middleware import RequestContextMiddleware, SecurityHeadersMiddleware
from app.core.static import mount_assets
from app.db.session import get_engine
from app.services import deployment
from app.services.mail import Mailer
from app.services.mpesa.daraja import DarajaClient
from app.services.organizations import worker


async def _scheduler(app: FastAPI) -> None:
    while True:
        try:
            await asyncio.to_thread(worker.run_due, app.state.settings, app.state.mailer)
        except Exception:  # keep the timer alive; details go to the log
            logging.getLogger("app.worker").exception("Scheduled work failed")
        await asyncio.sleep(60)


@asynccontextmanager
async def _lifespan(app: FastAPI):
    settings = app.state.settings
    task = None
    if settings.app_env != "testing":  # refuses to start on the other environment's database
        with Session(get_engine()) as db:
            deployment.claim(db, settings)
    if settings.run_scheduler and settings.app_env != "testing":
        task = asyncio.create_task(_scheduler(app))
    yield
    if task:
        task.cancel()
    app.state.daraja.close()


def create_app(settings: Settings | None = None, *, setup_logging: bool = True) -> FastAPI:
    settings = settings or get_settings()
    if setup_logging:
        configure_logging(settings)

    show_docs = not settings.is_production
    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        docs_url="/docs" if show_docs else None,
        redoc_url=None,
        lifespan=_lifespan,
        openapi_url="/openapi.json" if show_docs else None,
        # NOTE: FastAPI(debug=True) is deliberately never used: it can put stack traces in responses.
    )

    register_exception_handlers(app)

    # add_middleware puts the LAST one added outermost, so add innermost first.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts_list)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.is_production)

    app.state.settings = settings
    app.state.mailer = Mailer(settings)
    app.state.daraja = DarajaClient(settings.daraja_max_concurrent)
    app.include_router(link_router)
    app.include_router(health_router)
    app.include_router(golive.router)
    app.include_router(pages.router)
    api = APIRouter(prefix="/api/v1")
    for module in (auth, users, roles, platform, organization, clients, merchant, callbacks, webhooks, transactions,
                   audit_log, reports):
        api.include_router(module.router)
    api.include_router(golive.api)
    app.include_router(api)
    mount_assets(app, settings)
    return app
