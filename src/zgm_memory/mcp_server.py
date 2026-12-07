"""MCP server over stdio (newline-delimited JSON-RPC 2.0), standard library only.

The protocol surface a tools-only server needs is small: initialize, ping, tools/list and tools/call. Writing it
directly keeps `uvx 0gm-memory` to a single small wheel with no dependencies. Tool calls run on worker threads,
so a slow ask_memory never blocks ping or a second call. Nothing but protocol messages is written to stdout.
"""

from __future__ import annotations

import json
import sys
import threading
from collections.abc import Callable
from typing import Any, TextIO

from zgm_memory import __version__

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SERVER_NAME = "0gm-memory"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "ask_memory",
        "title": "Ask project memory",
        "description": (
            "Search this project's long-term memory (0GM-CMSA memory holding past agent sessions). Returns VERBATIM "
            "quotes of the relevant past messages, each with its session date, or NO RELEVANT MESSAGES. It does not "
            "answer: reason over the quotes yourself. Slow (seconds on a small wallet, up to about 100 s on a large "
            "one) and costs a few cents per call (about $0.07 on 0GM-2.0), so ask one specific, self-contained "
            "question rather than many small ones. Recent sessions may still be buffered locally; matches from the "
            "buffer are listed separately."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "What to look for: a specific description of the past messages you need, with any "
                    "names, files or identifiers you know.",
                }
            },
            "required": ["query"],
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
    {
        "name": "save_session",
        "title": "Save a session transcript",
        "description": (
            "Add a session transcript (Claude Code or Codex JSONL, or JSONL of {role, content, timestamp}) to this "
            "project's memory buffer. Secrets are redacted first. The buffer is written to wallet memory once it "
            "passes about 70K tokens; the reply says what was buffered and what was saved. Safe to call twice on one "
            "file: only new records are added."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "transcript_path": {"type": "string", "description": "Absolute path to the JSONL file."}
            },
            "required": ["transcript_path"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "memory_status",
        "title": "Memory status",
        "description": "What is buffered locally, what has been saved to wallet memory, the quota used and the last "
        "save. Free: no network call.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True},
    },
]

Handler = Callable[[dict[str, Any]], str]


class Server:
    def __init__(
        self, handlers: dict[str, Handler], stdin: TextIO | None = None, stdout: TextIO | None = None
    ):
        self.handlers = handlers
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self._out = threading.Lock()
        self._threads: list[threading.Thread] = []

    def send(self, msg: dict[str, Any]) -> None:
        line = json.dumps(msg, ensure_ascii=False)
        with self._out:
            self.stdout.write(line + "\n")
            self.stdout.flush()

    def _error(self, rid: Any, code: int, message: str) -> None:
        self.send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})

    def _result(self, rid: Any, result: dict[str, Any]) -> None:
        self.send({"jsonrpc": "2.0", "id": rid, "result": result})

    def handle(self, req: Any) -> None:
        if not isinstance(req, dict) or req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
            if isinstance(req, dict) and "id" in req and "method" not in req:
                return  # a response to a request we never send
            self._error(req.get("id") if isinstance(req, dict) else None, -32600, "invalid request")
            return
        method, rid, params = req["method"], req.get("id"), req.get("params") or {}
        is_note = "id" not in req
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
            self._result(
                rid,
                {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "title": "0GM-CMSA memory", "version": __version__},
                    "instructions": (
                        "Long-term memory for this project. Call ask_memory when the user refers to past work, earlier "
                        "decisions or anything you do not have in context. It returns dated verbatim quotes, not answers."
                    ),
                },
            )
        elif method == "ping":
            if not is_note:
                self._result(rid, {})
        elif method == "tools/list":
            self._result(rid, {"tools": TOOLS})
        elif method == "tools/call":
            name = params.get("name")
            fn = self.handlers.get(name)
            if fn is None:
                self._error(rid, -32602, f"unknown tool: {name}")
                return
            args = params.get("arguments") or {}
            t = threading.Thread(target=self._call, args=(rid, fn, args), daemon=True)
            self._threads.append(t)
            t.start()
        elif is_note:
            return  # notifications/initialized, notifications/cancelled, ...
        else:
            self._error(rid, -32601, f"method not found: {method}")

    def _call(self, rid: Any, fn: Handler, args: dict[str, Any]) -> None:
        try:
            text, err = fn(args), False
        except Exception as e:  # noqa: BLE001 - tool failures go back to the model as a tool error
            text, err = f"{type(e).__name__}: {e}", True
        self._result(rid, {"content": [{"type": "text", "text": text}], "isError": err})

    def serve(self) -> None:
        for line in self.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                self._error(None, -32700, "parse error")
                continue
            if isinstance(req, list):  # JSON-RPC batch (2025-03-26 only)
                for r in req:
                    self.handle(r)
            else:
                self.handle(req)
        for t in self._threads:  # let in-flight calls answer before exiting on EOF
            t.join(timeout=600)
