"""The HTML shells. They hold no data: scripts in /assets read it from /api/v1, where permissions are decided."""
from __future__ import annotations

from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

router = APIRouter()

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "manifest-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'; "
       "require-trusted-types-for 'script'; trusted-types 'none'")


def shell(request: Request, title: str, body: str, script: str) -> HTMLResponse:
    """Every page: one policy, one stylesheet, no inline script or style."""
    settings = request.app.state.settings
    environment = "LIVE" if settings.payment_environment == "production" else "SANDBOX"
    other_url = settings.sandbox_app_url if environment == "LIVE" else settings.live_app_url
    other_label = "sandbox" if environment == "LIVE" else "live"
    other_link = (f'<a class="env-link" href="{escape(other_url.rstrip("/"), quote=True)}/app">'
                  f'Open {other_label} site <span aria-hidden="true">↗</span></a>' if other_url else "")
    html = (f'<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{escape(title)} | {escape(settings.app_name)} {environment}</title>'
            f'<link rel="icon" href="/assets/favicon.svg" type="image/svg+xml">'
            f'<link rel="stylesheet" href="/assets/crawpay-tokens.css?v=d8-1">'
            f'<link rel="stylesheet" href="/assets/app.css?v=d4-2"></head>\n'
            f'<body class="{environment.lower()}"><div class="environment-corner">'
            f'<span class="env">{environment}</span>{other_link}</div>\n'
            f'{body}\n<script type="module" src="/assets/{script}?v=d4-2"></script></body></html>')
    return HTMLResponse(html, headers={"Content-Security-Policy": CSP, "Referrer-Policy": "no-referrer"})


def auth_layout(content: str) -> str:
    """Shared public account pages use the same local brand artwork."""
    return ('<div class="auth-layout"><aside class="auth-art" aria-label="CrawPay">'
            '<span class="auth-brand">CrawPay</span>'
            '<img class="pillar-logo" src="/assets/crawpay-pillar.svg?v=d1-3" alt="CrawPay pillar illuminated by a lamp">'
            '</aside>' + content + '</div>')


_APP = ('<div id="app"><main id="view" aria-live="polite"><p>Loading</p></main></div>\n'
        '<dialog id="dialog"></dialog><noscript><p>This dashboard needs JavaScript.</p></noscript>')


@router.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    return RedirectResponse("/app", status_code=302)


@router.get("/app", include_in_schema=False)
def dashboard(request: Request) -> HTMLResponse:
    return shell(request, "Dashboard", _APP, "app.js")


@router.get("/payment-receipt/{transaction_id}", include_in_schema=False)
def payment_receipt(transaction_id: int, request: Request) -> HTMLResponse:
    return shell(request, "Payment receipt", '<main id="receipt-view" class="receipt-view" aria-live="polite">'
                 '<p>Loading receipt</p></main>', "receipt.js")
