from __future__ import annotations

import io
import json
import os
import subprocess
import sys

from msa_memory.cli import main

from .conftest import FIXTURES


def test_version(capsys):
    try:
        main(["--version"])
    except SystemExit as e:
        assert e.code == 0
    assert "0gm-msa-memory" in capsys.readouterr().out


def test_missing_key_is_a_clear_error(capsys):
    assert main(["status"]) == 2
    assert "MSA_MEMORY_KEY" in capsys.readouterr().err


def test_save_no_flush_and_status(monkeypatch, capsys):
    monkeypatch.setenv("MSA_MEMORY_KEY", "k")
    assert main(["save", "--no-flush", str(FIXTURES / "claude_session.jsonl")]) == 0
    assert "(claude-code)" in capsys.readouterr().out
    assert main(["status", "--json"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["buffered_messages"] > 0 and st["memories_used"] == 0


def test_save_nothing(monkeypatch, capsys):
    monkeypatch.setenv("MSA_MEMORY_KEY", "k")
    assert main(["save"]) == 1


def test_hook_disabled_spawns_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("MSA_MEMORY_DISABLE", "1")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"transcript_path": "/nope"})))
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("spawned")))
    assert main(["hook"]) == 0


def test_hook_opted_out_project(monkeypatch, tmp_path):
    (tmp_path / ".msamemoryignore").write_text("*\n")
    monkeypatch.setattr(
        "sys.stdin", io.StringIO(json.dumps({"transcript_path": "/x.jsonl", "cwd": str(tmp_path)}))
    )
    spawned = []
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: spawned.append(a))
    assert main(["hook"]) == 0 and spawned == []


def test_hook_fast_path_imports_no_network_code(tmp_path):
    """The hook runs inside the agent's SessionEnd budget: no HTTP client, no transcript parser, no key lookup."""
    code = (
        "import io, sys, subprocess\n"
        "sys.stdin = io.StringIO('{}')\n"
        "subprocess.Popen = lambda *a, **k: (_ for _ in ()).throw(OSError('no spawn in test'))\n"
        "from msa_memory.entry import main\n"
        "main(['hook'])\n"
        "bad = [m for m in ('msa_memory.client', 'msa_memory.memory', 'msa_memory.transcripts', 'urllib.request')"
        " if m in sys.modules]\n"
        "print(bad)\n"
    )
    env = dict(os.environ, MSA_MEMORY_HOME=str(tmp_path))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60)
    assert r.stdout.strip() == "[]", r.stdout + r.stderr


def test_hook_never_fails_on_garbage(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert main(["hook"]) == 0


def test_hook_end_to_end_through_fake_router(fake_router, tmp_path):
    """Claude Code's SessionEnd JSON on stdin -> detached save -> local router. Waits with --wait."""
    hook_in = {"session_id": "s-1", "transcript_path": str(FIXTURES / "claude_session.jsonl"), "cwd": str(tmp_path),
               "hook_event_name": "SessionEnd", "reason": "other"}  # fmt: skip
    r = subprocess.run(
        [sys.executable, "-m", "msa_memory", "hook", "--wait"],
        input=json.dumps(hook_in),
        capture_output=True,
        text=True,
        env=dict(os.environ),
        timeout=60,
    )
    assert r.returncode == 0, r.stderr
    homes = list((tmp_path / "home" / "wallets").iterdir())
    log = (tmp_path / "home" / "hook.log").read_text()
    assert "SessionEnd" in log and "claude_session.jsonl (claude-code)" in log
    state = json.loads((homes[0] / "state.json").read_text())
    assert state["buffer"]


def test_forget_local(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("MSA_MEMORY_KEY", "k")
    main(["save", "--no-flush", str(FIXTURES / "plain.jsonl")])
    assert main(["forget", "--local"]) == 0
    assert not any((tmp_path / "home" / "wallets").iterdir())


def test_forget_wallet_needs_confirmation(monkeypatch, capsys):
    monkeypatch.setenv("MSA_MEMORY_KEY", "k")
    monkeypatch.setattr(
        "msa_memory.client.urllib_transport", lambda *a: (_ for _ in ()).throw(AssertionError("sent"))
    )
    assert main(["forget", "--wallet"]) == 1
    assert "--yes" in capsys.readouterr().out


def test_save_exit_codes(monkeypatch, capsys, tmp_path):
    """0 when buffered, 1 for a bad file, 3 when the save to the wallet fails (buffer kept), fast without network."""
    monkeypatch.setenv("MSA_MEMORY_KEY", "k")
    monkeypatch.setenv("MSA_MEMORY_BASE_URL", "https://127.0.0.1:9/v1")  # nothing listens on port 9
    big = tmp_path / "big.jsonl"
    with open(big, "w") as f:
        for i in range(160):
            role = "user" if i % 2 == 0 else "assistant"
            f.write(json.dumps({"role": role, "content": f"turn {i} " + "bay audit words " * 120}) + "\n")
    assert main(["save", str(tmp_path / "missing.jsonl")]) == 1
    import time

    t0 = time.monotonic()
    assert main(["save", str(big)]) == 3
    assert time.monotonic() - t0 < 10  # connection refused is not retried with backoff
    assert "Flush FAILED" in capsys.readouterr().out
    assert main(["status", "--json"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["buffered_messages"] == 160 and st["failed_flushes"] == 1


def test_hook_worker_exports_and_saves_an_opencode_session(monkeypatch, capsys, tmp_path):
    """The OpenCode plugin sends a session id; the worker exports it, saves it and deletes the export."""
    import subprocess as sp

    monkeypatch.setenv("MSA_MEMORY_KEY", "k")
    monkeypatch.setenv(
        "MSA_MEMORY_OPENCODE_BIN", "/bin/echo"
    )  # never actually run: subprocess.run is replaced
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return sp.CompletedProcess(cmd, 0, (FIXTURES / "opencode_session.json").read_bytes(), b"")

    monkeypatch.setattr("msa_memory.cli.subprocess.run", fake_run)
    payload = {
        "hook_event_name": "OpenCodeSessionIdle",
        "opencode_session_id": "ses_fixture0001abcd",
        "cwd": str(tmp_path),
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["hook-worker"]) == 0
    assert calls[0][1:] == ["session", "export", "ses_fixture0001abcd", "--standalone"]
    assert "(opencode)" in capsys.readouterr().out
    assert not list((tmp_path / "home" / "opencode").glob("*.json"))  # the unredacted export is not kept
    main(["status", "--json"])
    assert json.loads(capsys.readouterr().out)["buffered_messages"] > 0


def test_hook_worker_rejects_a_bad_opencode_session_id(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("MSA_MEMORY_KEY", "k")
    payload = {"opencode_session_id": "ses_x; rm -rf ~", "cwd": str(tmp_path)}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["hook-worker"]) == 1
    assert "not an OpenCode session id" in capsys.readouterr().out
