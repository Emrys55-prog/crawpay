"""Static files (/assets) and the favicon."""
from __future__ import annotations

import logging
import mimetypes

from fastapi import FastAPI
from fastapi.responses import FileResponse
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

from app.core.config import Settings
from app.core.errors import AppError

logger = logging.getLogger("app.static")

# Windows takes MIME types from the registry, which is often wrong or missing for these
# (e.g. .js as text/plain, .webmanifest unknown). Register them explicitly.
for _ext, _mime in {
    ".webmanifest": "application/manifest+json",
    ".svg": "image/svg+xml",
    ".js": "text/javascript",
    ".css": "text/css",
    ".ico": "image/x-icon",
    ".png": "image/png",
    ".webp": "image/webp",
}.items():
    mimetypes.add_type(_mime, _ext)


class AssetFiles(StaticFiles):
    """StaticFiles with an explicit Cache-Control (the default is none)."""

    def __init__(self, *args, cache_control: str, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._cache_control = cache_control

    async def get_response(self, path: str, scope: Scope):
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers.setdefault("Cache-Control", self._cache_control)
        return response


def mount_assets(app: FastAPI, settings: Settings) -> None:
    assets = settings.assets_dir
    if not assets.is_dir():
        logger.warning("Assets directory %s not found: /assets and /favicon.ico are disabled.", assets)
        return

    cache_control = "public, max-age=3600" if settings.is_production else "no-cache"
    app.mount("/assets", AssetFiles(directory=assets, cache_control=cache_control), name="assets")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> FileResponse:
        icon = assets / "favicon.ico"
        if not icon.is_file():
            raise AppError(404, "NOT_FOUND", "Not Found")
        return FileResponse(icon, media_type="image/x-icon", headers={"Cache-Control": cache_control})
