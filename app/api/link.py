"""The page that emailed setup and recovery links open."""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.api.pages import auth_layout, shell

router = APIRouter()

_BODY = """<main class="card"><h1 id="title">Account link</h1>
<p><label id="field" hidden>New password (15 or more characters)<input id="password" type="password" autocomplete="new-password"></label></p>
<p><button id="go" type="button" hidden></button></p>
<p id="status" role="status"></p><p><a href="/app">Go to sign in</a></p></main>"""


@router.get("/link", include_in_schema=False)
def link_page(request: Request) -> HTMLResponse:
    return shell(request, "Account link", auth_layout(_BODY), "link.js")
