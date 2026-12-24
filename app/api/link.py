"""The one page that emailed links open, until the dashboard arrives in Phase 9."""
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Account link</title></head>
<body><main><h1 id="title">Account link</h1>
<p><label id="field" hidden>New password (15 or more characters)<br><input id="password" type="password" autocomplete="new-password"></label></p>
<p><button id="go" type="button" hidden></button></p>
<p id="status" role="status"></p></main>
<script src="/assets/link.js"></script></body></html>"""

_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; connect-src 'self'; "
                               "frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "Referrer-Policy": "no-referrer",
}


@router.get("/link", include_in_schema=False)
def link_page() -> HTMLResponse:
    return HTMLResponse(_PAGE, headers=_HEADERS)
