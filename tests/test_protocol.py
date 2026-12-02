"""The MCP server, in-process and as a real subprocess."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time

from zgm_memory import __version__
from zgm_memory.mcp_server import TOOLS, Server


def run(lines, handlers=None):
    out = io.StringIO()
    inp = io.StringIO("".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lines))
    Server(handlers or {}, stdin=inp, stdout=out).serve()
    return [json.loads(x) for x in out.getvalue().splitlines()]


INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "0"},
    },
}


def test_initialize_echoes_supported_version():
    (r,) = run([INIT])
    assert r["id"] == 1
    assert r["result"]["protocolVersion"] == "2025-06-18"
    assert r["result"]["serverInfo"] == {
        "name": "0gm-memory",
        "title": "0GM-CMSA memory",
        "version": __version__,
    }
    assert "tools" in r["result"]["capabilities"]


def test_initialize_unknown_version_gets_latest():
    req = dict(INIT, params={"protocolVersion": "1999-01-01"})
    (r,) = run([req])
    assert r["result"]["protocolVersion"] == "2025-11-25"


def test_notifications_get_no_reply_and_ping_does():
    rs = run(
        [
            INIT,
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        ]
    )
    assert [r["id"] for r in rs] == [1, 2]
    assert rs[1]["result"] == {}


def test_tools_list_schema():
    (r,) = run([{"jsonrpc": "2.0", "id": 3, "method": "tools/list"}])
    tools = r["result"]["tools"]
    assert [t["name"] for t in tools] == ["ask_memory", "save_session", "memory_status"]
    for t in tools:
        assert t["inputSchema"]["type"] == "object"
        assert t["description"]


def test_tools_call_success_and_tool_error():
    def ok(a):
        return "echo " + a["query"]

    def boom(a):
        raise RuntimeError("no key")

    rs = run(
        [
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "ask_memory", "arguments": {"query": "x"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "memory_status", "arguments": {}},
            },
        ],
        {"ask_memory": ok, "memory_status": boom},
    )
    by_id = {r["id"]: r for r in rs}
    assert by_id[4]["result"] == {"content": [{"type": "text", "text": "echo x"}], "isError": False}
    assert by_id[5]["result"]["isError"] is True
    assert "RuntimeError: no key" in by_id[5]["result"]["content"][0]["text"]


def test_errors():
    rs = run(
        [
            "{not json",
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "nope"}},
            {"jsonrpc": "2.0", "id": 7, "method": "resources/list"},
            {"foo": "bar"},
        ]
    )
    codes = [r["error"]["code"] for r in rs]
    assert codes == [-32700, -32602, -32601, -32600]


def test_slow_tool_does_not_block_ping():
    def slow(a):
        time.sleep(0.3)
        return "done"

    rs = run(
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "ask_memory", "arguments": {"query": "q"}},
            },
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        ],
        {"ask_memory": slow},
    )
    assert [r["id"] for r in rs] == [2, 1]


def test_tool_descriptions_are_the_published_ones():
    assert {t["name"] for t in TOOLS} == {"ask_memory", "save_session", "memory_status"}


def _spawn(env):
    return subprocess.Popen(
        [sys.executable, "-m", "zgm_memory", "serve"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )


def test_subprocess_lists_tools_without_a_key(tmp_path):
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("ZGM_MEMORY_KEY", "ZG_API_KEY", "ZGM_MEMORY_KEY_SERVICE")
    }
    p = _spawn(env)
    reqs = [INIT, {"jsonrpc": "2.0", "method": "notifications/initialized"}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "memory_status", "arguments": {}}}]  # fmt: skip
    out, err = p.communicate("".join(json.dumps(r) + "\n" for r in reqs), timeout=30)
    rs = {r["id"]: r for r in map(json.loads, out.splitlines())}
    assert len(rs[2]["result"]["tools"]) == 3
    assert rs[3]["result"]["isError"] is True
    assert "ZGM_MEMORY_KEY" in rs[3]["result"]["content"][0]["text"]


def test_subprocess_save_and_ask_through_fake_router(fake_router, tmp_path):
    from .conftest import FIXTURES

    p = _spawn(dict(os.environ))
    reqs = [INIT,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "save_session", "arguments": {"transcript_path": str(FIXTURES / "codex_rollout.jsonl")}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "ask_memory", "arguments": {"query": "shadow ledger"}}}]  # fmt: skip
    # Calls run concurrently; send them one at a time so the save lands before the ask.
    p.stdin.write(json.dumps(reqs[0]) + "\n" + json.dumps(reqs[1]) + "\n")
    p.stdin.flush()
    seen = [json.loads(p.stdout.readline()), json.loads(p.stdout.readline())]
    p.stdin.write(json.dumps(reqs[2]) + "\n")
    p.stdin.close()
    seen.append(json.loads(p.stdout.readline()))
    p.wait(timeout=30)
    rs = {r["id"]: r for r in seen}
    assert "1 new records" not in rs[2]["result"]["content"][0]["text"]
    assert "NOT yet in wallet memory" in rs[2]["result"]["content"][0]["text"]
    assert "NO RELEVANT MESSAGES" in rs[3]["result"]["content"][0]["text"]
    assert "BRM_SHADOW_LEDGER_TAP" in rs[3]["result"]["content"][0]["text"]  # from the local buffer
    assert len(fake_router.bodies) == 1  # only the ask went out
