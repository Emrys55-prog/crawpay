import asyncio
import json

import httpx2

from app.services.webhooks import inspector, sender


def test_inspector_redacts_nested_secrets_and_phones():
    value = '{"phone":"+254 712 345 678","nested":{"token":"secret-value","ok":"yes"}}'
    result = json.loads(inspector.safe_text(value))
    assert result == {"phone": "[phone redacted]", "nested": {"token": "[redacted]", "ok": "yes"}}
    assert "secret-value" not in inspector.safe_text("Authorization: secret-value")
    assert "whsec_" not in inspector.safe_text("bad whsec_example")
    assert inspector.redact({"phone": 254712345678})["phone"] == "[phone redacted]"


def test_error_excerpt_is_bounded_and_skips_encoded_bodies():
    class Response:
        headers = {"content-type": "text/plain"}

        async def aiter_raw(self):
            yield b"x" * 4000

    assert len(asyncio.run(sender._error_excerpt(Response()))) == sender.MAX_RESPONSE_BYTES
    Response.headers = {"content-type": "text/plain", "content-encoding": "gzip"}
    assert asyncio.run(sender._error_excerpt(Response())) is None


def test_sender_captures_error_excerpt_without_following_redirects(make_settings):
    class Stream(httpx2.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"error":"upstream unavailable"}'

    calls = []

    def handler(request):
        calls.append(request)
        return httpx2.Response(302, headers={"content-type": "application/json", "location": "https://other.example"},
                               stream=Stream())

    result = asyncio.run(sender.send("https://shop.example.com/hook", b"{}", {}, make_settings(),
        lookup=lambda host, port: ["8.8.8.8"], transport=httpx2.MockTransport(handler)))
    assert result.result == "redirect" and result.status == 302
    assert result.response_excerpt == '{"error":"upstream unavailable"}' and len(calls) == 1
