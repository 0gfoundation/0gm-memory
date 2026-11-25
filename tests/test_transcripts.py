from __future__ import annotations

import json

import pytest

from msa_memory.config import parse_ignore
from msa_memory.transcripts import (
    claude_project_dir,
    claude_sessions,
    codex_sessions,
    detect_format,
    is_own_tool,
    read_transcript,
    touches_sensitive,
)

from .conftest import FIXTURES


def texts(t):
    return [(r.role, r.text) for r in t.records]


def test_claude_code():
    t = read_transcript(FIXTURES / "claude_session.jsonl")
    assert t.format == "claude-code"
    assert t.cwd == "/home/dev/brindlemoor"
    assert t.session_id == "s-1"
    joined = "\n".join(r.text for r in t.records)
    assert "fails to bind on 8080" in joined
    assert "internal note" not in joined  # <system-reminder> stripped
    assert "SIDECHAIN" not in joined and "META" not in joined and "/clear" not in joined
    assert "hmm" not in joined  # thinking blocks left out
    assert "[tool call Read:" in joined
    assert "[tool result: listen_port = 8080]" in joined
    assert "kestrel-proxy holds 8080" in joined
    assert all(r.date == "2026-10-02" for r in t.records)


def test_claude_code_drops_sensitive_file_output():
    t = read_transcript(FIXTURES / "claude_session.jsonl")
    joined = "\n".join(r.text for r in t.records)
    assert "FIXTURE-PASSWORD" not in joined
    assert "[tool result omitted: sensitive file]" in joined


def test_codex_current_format():
    t = read_transcript(FIXTURES / "codex_rollout.jsonl")
    assert t.format == "codex"
    assert t.cwd == "/home/dev/brindlemoor" and t.session_id == "cx-1"
    roles_texts = texts(t)
    joined = "\n".join(x for _, x in roles_texts)
    assert "DEVELOPER PROMPT" not in joined
    assert "<environment_context>" not in joined
    assert joined.count("How do I turn on the shadow ledger writer?") == 1  # event_msg duplicate skipped
    assert "[tool call exec_command:" in joined and "grep -rn SHADOW" in joined
    assert "BRM_SHADOW_LEDGER_TAP" in joined
    assert "KEY MATERIAL" not in joined  # cat deploy/id_rsa
    assert roles_texts[-1] == ("assistant", "Set BRM_SHADOW_LEDGER_TAP=1 before starting the service.")
    assert all(r.date == "2026-10-09" for r in t.records)


def test_codex_legacy_format():
    t = read_transcript(FIXTURES / "codex_legacy.jsonl")
    assert t.format == "codex"
    assert texts(t) == [
        ("user", "Which function had the race?"),
        ("assistant", "reconcile_manifest_batch() in ledger/reconcile.py."),
    ]


def test_plain():
    t = read_transcript(FIXTURES / "plain.jsonl")
    assert t.format == "plain"
    assert texts(t) == [("user", "What did we name the cache?"), ("assistant", "tile_lru_cache")]
    assert t.records[0].date == "2026-10-16"


def test_unknown_format(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text('{"foo": 1}\n')
    with pytest.raises(ValueError):
        read_transcript(p)


def test_partial_last_line_is_tolerated(tmp_path):
    p = tmp_path / "live.jsonl"
    p.write_text((FIXTURES / "plain.jsonl").read_text() + '{"role": "user", "cont')
    assert len(read_transcript(p).records) == 2


def test_detect_format_empty():
    assert detect_format([]) == "unknown"


def test_tool_results_are_clipped(tmp_path):
    long = "x" * 5000
    rows = [
        {"type": "assistant", "uuid": "a", "sessionId": "s", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t", "name": "Bash", "input": {"command": "ls"}}]}},
        {"type": "user", "uuid": "u", "sessionId": "s", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t", "content": [{"type": "text", "text": long}]}]}},
    ]  # fmt: skip
    p = tmp_path / "s.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows))
    t = read_transcript(p, tool_result_chars=100)
    assert len(t.records[1].text) < 200 and t.records[1].text.endswith("[...]]")


@pytest.mark.parametrize(
    "tool_input,expected",
    [
        ({"file_path": "/p/.env"}, True),
        ({"file_path": "/p/.env.production"}, True),
        ({"command": "cat ~/.aws/credentials"}, True),
        ({"command": "openssl rsa -in server.pem"}, True),
        ('{"cmd": "cat secrets.yaml"}', True),
        ({"file_path": "/p/src/env.py"}, False),
        ({"command": "pytest -q"}, False),
        ({"file_path": "/p/README.md"}, False),
    ],
)
def test_touches_sensitive(tool_input, expected):
    assert touches_sensitive(tool_input) is expected


def test_project_path_rules_drop_output(tmp_path):
    rules = parse_ignore("path:internal/**\npath:*.sql\n", root=tmp_path)
    assert rules.path_ignored(str(tmp_path / "internal" / "plan.md"))
    assert rules.path_ignored("/anywhere/dump.sql")
    assert not rules.path_ignored(str(tmp_path / "src" / "a.py"))


def test_session_discovery(tmp_path, monkeypatch):
    proj = tmp_path / "my proj"
    proj.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    d = claude_project_dir(proj)
    assert d.name == str(proj.resolve()).replace("/", "-").replace(" ", "-").replace("_", "-") or d.name
    d.mkdir(parents=True)
    (d / "a.jsonl").write_text("{}")
    assert claude_sessions(proj) == [d / "a.jsonl"]

    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    day = tmp_path / "codex" / "sessions" / "2026" / "10" / "09"
    day.mkdir(parents=True)
    mine = day / "rollout-2026-10-09T10-00-00-a.jsonl"
    other = day / "rollout-2026-10-09T11-00-00-b.jsonl"
    mine.write_text(json.dumps({"type": "session_meta", "payload": {"cwd": str(proj.resolve())}}) + "\n")
    other.write_text(json.dumps({"type": "session_meta", "payload": {"cwd": "/elsewhere"}}) + "\n")
    assert codex_sessions(proj) == [mine]


# ---------- our own tools are never saved ----------


def _jsonl(tmp_path, name, lines):
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    return p


def _claude(i, role, content, ts="2026-11-24T10:00:00Z"):
    return {
        "type": role,
        "uuid": f"u{i}",
        "sessionId": "s",
        "timestamp": ts,
        "message": {"role": role, "content": content},
    }


ASK = "mcp__plugin_0gm-msa-memory_0gm-msa-memory__ask_memory"
QUOTES = (
    '[2026-11-20] User: "port 47831"\n\n[msa: memory tool read_memory, 3 memory documents read, 9s, $0.0100]'
)


def test_claude_recall_turn_keeps_only_the_question(tmp_path):
    p = _jsonl(
        tmp_path,
        "c.jsonl",
        [
            _claude(1, "user", "Which port did we pick, and why?"),
            _claude(
                2, "assistant", [{"type": "tool_use", "id": "t1", "name": ASK, "input": {"query": "port"}}]
            ),
            _claude(3, "user", [{"type": "tool_result", "tool_use_id": "t1", "content": QUOTES}]),
            _claude(4, "assistant", [{"type": "text", "text": "Memory says 47831 (wallet memory)."}]),
            _claude(5, "user", "Now rename the env var."),
            _claude(
                6,
                "assistant",
                [{"type": "tool_use", "id": "t2", "name": "Edit", "input": {"file_path": "c.py"}}],
            ),
            _claude(7, "user", [{"type": "tool_result", "tool_use_id": "t2", "content": "ok"}]),
            _claude(8, "assistant", [{"type": "text", "text": "Renamed."}]),
        ],
    )
    texts = [r.text for r in read_transcript(p).records]
    assert texts[0] == "Which port did we pick, and why?"
    assert not any("47831" in t or "msa: memory tool" in t or ASK in t for t in texts)
    assert "Renamed." in texts and any("tool call Edit" in t for t in texts)


def test_claude_turn_with_other_tools_keeps_its_answer(tmp_path):
    p = _jsonl(
        tmp_path,
        "c.jsonl",
        [
            _claude(1, "user", "Check memory, then fix the bug."),
            _claude(
                2, "assistant", [{"type": "tool_use", "id": "t1", "name": ASK, "input": {"query": "bug"}}]
            ),
            _claude(3, "user", [{"type": "tool_result", "tool_use_id": "t1", "content": QUOTES}]),
            _claude(
                4,
                "assistant",
                [{"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "pytest"}}],
            ),
            _claude(5, "user", [{"type": "tool_result", "tool_use_id": "t2", "content": "1 passed"}]),
            _claude(6, "assistant", [{"type": "text", "text": "Fixed and tested."}]),
        ],
    )
    texts = [r.text for r in read_transcript(p).records]
    assert "Fixed and tested." in texts
    assert not any("msa: memory tool" in t for t in texts)


def _codex(kind, payload, ts="2026-11-24T10:00:00Z"):
    return {"timestamp": ts, "type": kind, "payload": payload}


def test_codex_script_call_and_wait_of_our_tool_are_dropped(tmp_path):
    def msg(role, text):
        kind = "input_text" if role == "user" else "output_text"
        return _codex(
            "response_item", {"type": "message", "role": role, "content": [{"type": kind, "text": text}]}
        )

    p = _jsonl(
        tmp_path,
        "rollout-x.jsonl",
        [
            _codex("session_meta", {"id": "s", "cwd": "/p"}),
            msg("user", "Why UTC timestamps?"),
            _codex(
                "response_item",
                {
                    "type": "custom_tool_call",
                    "call_id": "c1",
                    "name": "exec",
                    "input": 'text(await tools.mcp__0gm_msa_memory__ask_memory({query:"utc"}))',
                },
            ),
            _codex(
                "response_item", {"type": "custom_tool_call", "call_id": "c2", "name": "wait", "input": "{}"}
            ),
            _codex("response_item", {"type": "custom_tool_call_output", "call_id": "c2", "output": QUOTES}),
            msg("assistant", "Because of the Hamburg DST switch (local buffer)."),
        ],
    )
    texts = [r.text for r in read_transcript(p).records]
    assert texts == ["Why UTC timestamps?"]


@pytest.mark.parametrize(
    ("name", "tool_input", "own"),
    [
        ("mcp__plugin_0gm-msa-memory_0gm-msa-memory__ask_memory", None, True),
        ("mcp__0gm_msa_memory__memory_status", None, True),
        ("msa_ask_memory", None, True),
        ("ToolSearch", {"query": "select:mcp__plugin_0gm-msa-memory_0gm-msa-memory__ask_memory"}, True),
        ("Bash", {"command": "grep -rn ask_memory src"}, False),
        ("Read", {"file_path": "/repo/ask_memory.py"}, False),
        ("my_ask_memory", None, False),
        ("0gm-msa-memory_ask_memory", None, True),  # OpenCode's <server>_<tool>
        (
            "execute",
            {"code": 'return await tools["0gm-msa-memory"].ask_memory({query: "x"})'},
            True,
        ),  # Code Mode
    ],
)
def test_is_own_tool(name, tool_input, own):
    assert is_own_tool(name, tool_input) is own


def test_non_utf8_bytes_do_not_break_parsing(tmp_path):
    p = tmp_path / "bad.jsonl"
    good = json.dumps({"role": "user", "content": "caf\u00e9 order"}).encode()
    p.write_bytes(
        good + b"\n" + b'{"role": "assistant", "content": "ok \xff\xfe broken"}\n' + b"\xff\xff not json\n"
    )
    t = read_transcript(p)
    assert [r.role for r in t.records] == ["user", "assistant"] and "café" in t.records[0].text


def test_codex_tool_discovery_listing_our_schemas_counts_as_ours(tmp_path):
    def msg(role, text):
        kind = "input_text" if role == "user" else "output_text"
        return _codex(
            "response_item", {"type": "message", "role": role, "content": [{"type": kind, "text": text}]}
        )

    listing = (
        '[{"name":"mcp__0gm_msa_memory__ask_memory","description":"Search this project\'s long-term memory '
        '(a 0GM-MSA wallet holding past agent sessions)."}]'
    )
    p = _jsonl(
        tmp_path,
        "rollout-y.jsonl",
        [
            _codex("session_meta", {"id": "s", "cwd": "/p"}),
            msg("user", "Why was WAL rejected?"),
            _codex(
                "response_item",
                {
                    "type": "custom_tool_call",
                    "call_id": "d1",
                    "name": "exec",
                    "input": 'text(ALL_TOOLS.filter(x=>x.name.includes("msa_memory")))',
                },
            ),  # fmt: skip
            _codex("response_item", {"type": "custom_tool_call_output", "call_id": "d1", "output": listing}),
            _codex(
                "response_item",
                {
                    "type": "custom_tool_call",
                    "call_id": "d2",
                    "name": "exec",
                    "input": 'text(await tools.mcp__0gm_msa_memory__ask_memory({query:"wal"}))',
                },
            ),  # fmt: skip
            _codex("response_item", {"type": "custom_tool_call_output", "call_id": "d2", "output": QUOTES}),
            msg("assistant", "WAL was rejected because of NFS (wallet memory)."),
        ],
    )
    assert [r.text for r in read_transcript(p).records] == ["Why was WAL rejected?"]


# ---------- OpenCode ----------


def test_opencode_export():
    t = read_transcript(FIXTURES / "opencode_session.json")
    assert (t.format, t.cwd, t.session_id) == ("opencode", "/work/pallet-ledger", "ses_fixture0001abcd")
    texts = [r.text for r in t.records]
    assert texts[0].startswith("Move the dev server to port 47831")
    assert any("[tool call read:" in x for x in texts) and any("PORT = 8080" in x for x in texts)
    assert "Done: the default port is now 47831." in texts
    assert not any("thinking about config" in x for x in texts)  # reasoning is left out
    assert {r.date for r in t.records} == {"2026-11-23"}  # from millisecond timestamps, UTC


def test_opencode_sensitive_file_output_is_dropped():
    texts = [r.text for r in read_transcript(FIXTURES / "opencode_session.json").records]
    assert "[tool result omitted: sensitive file]" in texts
    assert not any("SCANNER_PASSWORD" in x for x in texts)


def test_opencode_recall_turn_keeps_only_the_question():
    texts = [r.text for r in read_transcript(FIXTURES / "opencode_session.json").records]
    assert texts[-1] == "Which port did we pick last week?"
    assert not any("msa: memory tool" in x or "ask_memory" in x or "wallet memory" in x for x in texts)


@pytest.mark.parametrize(
    "output",
    [
        "[msa: memory tool read_memory, 3 memory documents read, 9s, $0.0100]",  # before the 0GM-2.0 naming
        "[0GM-CMSA: memory tool read_memory, 3 memory documents read, 9s, $0.0100]",
        "Search this project's long-term memory (a 0GM-MSA wallet holding past agent sessions).",
        "Search this project's long-term memory (0GM-CMSA memory holding past agent sessions).",
    ],
)
def test_own_output_matches_old_and_new_naming(output):
    from msa_memory.mcp_server import TOOLS
    from msa_memory.transcripts import _OWN_OUTPUT

    assert _OWN_OUTPUT.search(output)
    assert _OWN_OUTPUT.search(TOOLS[0]["description"])
