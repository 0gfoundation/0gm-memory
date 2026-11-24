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
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("spawned")))
    assert main(["hook"]) == 0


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
    log = (homes[0] / "hook.log").read_text()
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
