from __future__ import annotations

import json
import os
import socketserver
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from zgm_memory.client import RouterClient
from zgm_memory.config import Settings

FIXTURES = Path(__file__).parent / "fixtures"
FAKE_KEY = "test-key-not-a-real-wallet"


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """No test touches the real data dir, a real key or a real .0gmmemoryignore."""
    # Every setting under its current or pre-rename name (ZGM_MEMORY_*, MSA_MEMORY_*, MSA_KEY_SERVICE).
    for name in list(os.environ):
        if name.startswith(("ZGM_MEMORY_", "MSA_MEMORY_", "CLAUDE_PLUGIN_OPTION_")) or name in (
            "ZG_API_KEY",
            "MSA_KEY_SERVICE",
        ):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ZGM_MEMORY_HOME", str(tmp_path / "home"))
    # Never read a real OpenCode database or run a real opencode binary.
    monkeypatch.setenv("OPENCODE_DB", str(tmp_path / "no-opencode.db"))
    monkeypatch.setenv("ZGM_MEMORY_OPENCODE_BIN", str(tmp_path / "no-opencode-bin"))
    monkeypatch.chdir(tmp_path)
    yield


def compacted(archived: int, usd_micro: int = 1100) -> dict:
    return {
        "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}],
        "x_0g_trace": {"billing": {"total_cost_usd_micro": usd_micro}, "request_id": "req-1"},
        "msa": {
            "auto_compact": {"status": "compacted", "newly_archived_messages": archived, "memory_id": "m-1"}
        },
    }


def not_compacted(server_tokens: int) -> dict:
    return {
        "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}],
        "msa": {"auto_compact": {"status": "below_threshold", "active_prompt_tokens": server_tokens}},
    }


def answer(text: str) -> dict:
    return {
        "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
        "x_0g_trace": {"billing": {"total_cost_usd_micro": 3000}},
        "msa": {"auto": {"tool_called": "memory_search"}, "read_document_ids": ["d1", "d2"]},
    }


class FakeTransport:
    """Records every request; replies from a queue of (status, json) or a callable."""

    def __init__(self, replies=None):
        self.replies = list(replies or [])
        self.requests: list[dict] = []
        self.headers: list[dict] = []

    def __call__(self, req, timeout):
        body = json.loads(req.data)
        self.requests.append(body)
        self.headers.append(dict(req.headers))
        r = self.replies.pop(0) if self.replies else (200, answer("NO RELEVANT MESSAGES."))
        if isinstance(r, BaseException):
            raise r
        status, payload = r
        return status, json.dumps(payload).encode()

    @property
    def raw(self) -> str:
        return json.dumps(self.requests)


@pytest.fixture
def settings(tmp_path):
    # Built directly so tests can use a small flush size; from_env refuses one below the server threshold.
    return Settings(key=FAKE_KEY, key_source="test", home=tmp_path / "home", flush_tokens=2000)


@pytest.fixture
def make_client():
    def _make(transport):
        return RouterClient(
            FAKE_KEY, "https://router.invalid/v1", max_retries=2, transport=transport, sleep=lambda s: None
        )

    return _make


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        self.server.bodies.append(body)  # type: ignore[attr-defined]
        reply = self.server.reply(body)  # type: ignore[attr-defined]
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class _Server(ThreadingHTTPServer):
    def server_bind(self):  # skip HTTPServer's getfqdn(), which can take seconds on macOS
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


@pytest.fixture
def fake_router(monkeypatch):
    """A local HTTP router for subprocess tests. Saves are compacted; asks answer NO RELEVANT MESSAGES."""
    srv = _Server(("127.0.0.1", 0), _Handler)
    srv.bodies = []

    def reply(body):
        msgs = body["messages"]
        if len(msgs) > 1:
            return compacted(len(msgs) - 2)
        return answer("NO RELEVANT MESSAGES.")

    srv.reply = reply
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    monkeypatch.setenv("ZGM_MEMORY_BASE_URL", f"http://127.0.0.1:{srv.server_port}/v1")
    monkeypatch.setenv("ZGM_MEMORY_ALLOW_HTTP", "1")
    monkeypatch.setenv("ZGM_MEMORY_KEY", FAKE_KEY)
    yield srv
    srv.shutdown()
