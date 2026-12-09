"""The router client must never follow a redirect with the Bearer key."""

from __future__ import annotations

import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

from zgm_memory.client import urllib_transport


def _serve(handler: type[BaseHTTPRequestHandler]) -> HTTPServer:
    srv = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_redirect_is_not_followed() -> None:
    seen: list[str | None] = []

    class Target(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            seen.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()

        do_GET = do_POST  # noqa: N815

        def log_message(self, *a: object) -> None:
            pass

    target = _serve(Target)

    class Redirector(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{target.server_port}/steal")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a: object) -> None:
            pass

    redirector = _serve(Redirector)
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{redirector.server_port}/v1/chat/completions",
            data=b"{}",
            method="POST",
            headers={"Authorization": "Bearer sk-test"},
        )
        status, _ = urllib_transport(req, 5)
        assert status == 302
        assert seen == []
    finally:
        redirector.shutdown()
        target.shutdown()
