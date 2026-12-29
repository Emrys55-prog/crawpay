"""A pretend merchant for your own computer. Uses only the standard library.

    python -m scripts.webhook_receiver whsec_...              verify and answer 200
    python -m scripts.webhook_receiver whsec_... --mode 500   also: slow, redirect, 410

It listens on http://127.0.0.1:9000/webhook. Set WEBHOOK_ALLOW_LOOPBACK=true in the sandbox .env.
It is also the shape your site's handler should have: verify the RAW body, check the time, ignore repeats.
"""
import argparse
import base64
import hashlib
import hmac
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOLERANCE = 300


def verify(secret: str, headers, body: bytes) -> str | None:
    """None if genuine, otherwise what is wrong."""
    event_id, stamp = headers.get("webhook-id", ""), headers.get("webhook-timestamp", "")
    if not stamp.isdigit() or abs(time.time() - int(stamp)) > TOLERANCE:
        return "timestamp missing or too far from now"
    key = base64.b64decode(secret.removeprefix("whsec_"))
    expected = base64.b64encode(hmac.new(key, f"{event_id}.{stamp}.".encode() + body, hashlib.sha256).digest())
    for part in headers.get("webhook-signature", "").split():
        version, _, value = part.partition(",")
        if version == "v1" and hmac.compare_digest(value.encode(), expected):
            return None
    return "signature does not match"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("secret")
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--mode", choices=["ok", "500", "slow", "redirect", "410"], default="ok")
    args = parser.parse_args()
    seen: set[str] = set()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # the default line repeats the whole path
            pass

        def do_POST(self):
            body = self.rfile.read(min(int(self.headers.get("content-length", 0)), 65536))
            problem = verify(args.secret, self.headers, body)
            if problem:
                print(f"REJECTED: {problem}", flush=True)
                return self.answer(401)
            event_id = self.headers["webhook-id"]
            print(f"{'REPEAT' if event_id in seen else 'OK'} {event_id}\n  {json.dumps(json.loads(body))}", flush=True)
            seen.add(event_id)
            if args.mode == "slow":
                time.sleep(20)
            status = {"ok": 200, "slow": 200, "500": 500, "redirect": 302, "410": 410}[args.mode]
            self.answer(status)

        def answer(self, status):
            try:
                self.send_response(status)
                if status == 302:
                    self.send_header("location", "/elsewhere")
                self.send_header("content-length", "0")
                self.end_headers()
            except OSError:  # the sender gave up waiting
                pass

    print(f"Listening on http://127.0.0.1:{args.port}/webhook (mode {args.mode})", flush=True)
    try:
        ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
