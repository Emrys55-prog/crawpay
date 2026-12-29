"""The HTML shells. They hold no data: scripts in /assets read it from /api/v1, where permissions are decided."""
from __future__ import annotations

from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

router = APIRouter()

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "manifest-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'; "
       "require-trusted-types-for 'script'; trusted-types 'none'")


def shell(request: Request, title: str, body: str, script: str) -> HTMLResponse:
    """Every page: one policy, one stylesheet, no inline script or style."""
    settings = request.app.state.settings
    environment = "LIVE" if settings.payment_environment == "production" else "SANDBOX"
    html = (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{escape(title)} | {escape(settings.app_name)} {environment}</title>'
            f'<link rel="icon" href="/assets/favicon.svg" type="image/svg+xml">'
            f'<link rel="stylesheet" href="/assets/app.css"></head>\n'
            f'<body class="{environment.lower()}"><div class="env">{environment}: '
            f'{"real money moves here" if environment == "LIVE" else "test payments only"}</div>\n'
            f'{body}\n<script type="module" src="/assets/{script}"></script></body></html>')
    return HTMLResponse(html, headers={"Content-Security-Policy": CSP, "Referrer-Policy": "no-referrer"})


_APP = ('<div id="app"><main id="view" aria-live="polite"><p>Loading</p></main></div>\n'
        '<dialog id="dialog"></dialog><noscript><p>This dashboard needs JavaScript.</p></noscript>')


@router.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    return RedirectResponse("/app", status_code=302)


@router.get("/app", include_in_schema=False)
def dashboard(request: Request) -> HTMLResponse:
    return shell(request, "Dashboard", _APP, "app.js")
