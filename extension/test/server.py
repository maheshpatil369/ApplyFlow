"""Mock job sites for testing the extension (no real application is ever sent anywhere).

python extension/test/server.py [port]   ->  /greenhouse.html  /workday.html  /captcha.html
POST /submit (multipart form) and /submit-json are stored; GET /last returns the latest submission as JSON,
GET /reset forgets it.
"""

from __future__ import annotations

import email.parser
import email.policy
import json
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
LAST: dict = {}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(FIXTURES), **kw)

    def log_message(self, *a):  # quiet
        pass

    def do_GET(self):
        if self.path == "/reset":
            LAST.clear()
            self._ok(b"{}", "application/json")
            return
        if self.path == "/last":
            body = json.dumps(LAST).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length)
        LAST.clear()
        if self.path == "/submit-json":
            LAST.update({"kind": "json", "data": json.loads(raw or b"{}")})
            self._ok(b'{"ok":true}', "application/json")
            return
        ctype = self.headers.get("Content-Type", "")
        fields: dict = {}
        files: dict = {}
        if ctype.startswith("multipart/"):
            msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + raw)
            for part in msg.iter_parts():
                name = part.get_param("name", header="content-disposition")
                fname = part.get_filename()
                payload = part.get_payload(decode=True) or b""
                if fname:
                    files[name] = {"filename": fname, "size": len(payload), "pdf": payload.startswith(b"%PDF")}
                else:
                    fields.setdefault(name, []).append(payload.decode())
        else:
            from urllib.parse import parse_qs

            fields = parse_qs(raw.decode())
        LAST.update({"kind": "form", "path": self.path, "fields": fields, "files": files})
        page = b"<!doctype html><title>Thank you</title><h1>Thank you for applying!</h1><p>Your application reference number: AC-12345</p>"
        self._ok(page, "text/html")

    def _ok(self, body: bytes, ctype: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8770
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
