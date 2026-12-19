"""HTTP layer only. Run: python3 server.py  (PORT env var, default 8000). Standard library, no installs."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from alcovia.service import Service

SERVICE = Service()


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, code, message):
        self._send(status, {"ok": False, "error": {"code": code, "message": message}})

    def do_GET(self):
        if self.path.rstrip("/") == "/tools":
            return self._send(200, SERVICE.list_tools())
        self._error(404, "not_found", "Unknown endpoint.")

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if path == "/reset":
            return self._send(200, SERVICE.reset())
        if not path.startswith("/tools/"):
            return self._error(404, "not_found", "Unknown endpoint.")
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return self._error(400, "invalid_request", "Body is not valid JSON.")
        # Tool-level results (success or refusal) are HTTP 200; the envelope carries ok/error.
        self._send(200, SERVICE.call(path[len("/tools/"):], body))

    def log_message(self, fmt, *args):
        if os.environ.get("QUIET") != "1":
            super().log_message(fmt, *args)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print(f"Alcovia tool service on http://127.0.0.1:{port}  (now = {SERVICE.store.meta['now']})")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
