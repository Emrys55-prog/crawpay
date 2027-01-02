"""Serve local report previews with sample data on 127.0.0.1:8765."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[3]


class PreviewHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def do_HEAD(self):
        self.send_error(405)

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        if path.startswith("/assets/"):
            assets = (ROOT / "public" / "assets").resolve()
            target = (assets / path.removeprefix("/assets/")).resolve()
            if not target.is_relative_to(assets) or not target.is_file():
                self.send_error(404)
                return
            self.path = "/public/assets/" + target.relative_to(assets).as_posix()
        elif path == "/":
            self.path = "/tests/dashboard/fixtures/takings.html"
        elif self.path == "/preview.js":
            self.path = "/tests/dashboard/fixtures/takings-preview.js"
        else:
            self.send_error(404)
            return
        super().do_GET()


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8765), PreviewHandler).serve_forever()
