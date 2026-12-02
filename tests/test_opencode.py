"""OpenCode backfill: reading OpenCode's database (built here in its real layout), the command fallback, filters and
idempotence with the plugin's export path."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import time

import pytest

from zgm_memory import opencode
from zgm_memory.cli import main
from zgm_memory.transcripts import opencode_transcript, read_transcript

from .conftest import FIXTURES

EXPORT = json.loads((FIXTURES / "opencode_session.json").read_text())
SCHEMA = [
    "CREATE TABLE session_v2 (id TEXT PRIMARY KEY, project_id TEXT, parent_id TEXT, directory TEXT, title TEXT,"
    " time_created INTEGER, time_updated INTEGER, time_archived INTEGER)",
    "CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, type TEXT, seq INTEGER,"
    " time_created INTEGER, time_updated INTEGER, data TEXT)",
    "CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT, call_id TEXT,"
    " time_created INTEGER, time_updated INTEGER, data TEXT)",
]


def make_db(path, sessions):
    """sessions: list of (export-shaped doc, directory, parent_id)."""
    con = sqlite3.connect(path)
    for stmt in SCHEMA:
        con.execute(stmt)
    for doc, directory, parent in sessions:
        sid, t0 = doc["info"]["id"], doc["info"]["time"]["created"]
        con.execute(
            "INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,NULL)",
            (
                sid,
                "p",
                parent,
                directory,
                doc["info"].get("title"),
                t0,
                doc["info"]["time"].get("updated", t0),
            ),
        )
        for seq, m in enumerate(doc["messages"]):
            data = {k: v for k, v in m.items() if k not in ("id", "type", "content")}
            if m["type"] == "assistant":
                data["content"] = []  # OpenCode keeps an assistant message's parts in session_part
                for i, part in enumerate(m.get("content") or []):
                    con.execute(
                        "INSERT INTO session_part VALUES (?,?,?,?,?,?,?,?)",
                        (m["id"], sid, i, part["type"], part.get("id"), 0, 0, json.dumps(part)),
                    )
            con.execute(
                "INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                (m["id"], sid, m["type"], seq, m["time"]["created"], 0, json.dumps(data)),
            )
    con.commit()
    con.close()


def variant(sid, directory, text, updated):
    doc = json.loads(json.dumps(EXPORT))
    doc["info"].update(
        id=sid, location={"directory": directory}, time={"created": updated, "updated": updated}
    )
    doc["messages"][0]["text"] = text
    for m in doc["messages"]:
        m["id"] = f"{m['id']}_{sid[4:]}"  # message ids are unique across sessions in OpenCode's database
    return doc


@pytest.fixture
def db(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    (proj / "sub").mkdir(parents=True)
    other = tmp_path / "other"
    other.mkdir()
    old = int(time.mktime((2026, 9, 1, 12, 0, 0, 0, 0, -1)) * 1000)
    new = int(time.mktime((2026, 11, 20, 12, 0, 0, 0, 0, -1)) * 1000)
    path = tmp_path / "opencode.db"
    make_db(
        path,
        [
            (
                variant("ses_projold00001", str(proj), "September decision about bay labels.", old),
                str(proj),
                None,
            ),
            (
                variant("ses_projnew00001", str(proj / "sub"), "November decision about the port.", new),
                str(proj / "sub"),
                None,
            ),
            (variant("ses_child0000001", str(proj), "Subagent chatter.", new), str(proj), "ses_projnew00001"),
            (variant("ses_other0000001", str(other), "Another project.", new), str(other), None),
        ],
    )
    monkeypatch.setenv("OPENCODE_DB", str(path))
    monkeypatch.setenv("ZGM_MEMORY_KEY", "k")
    return proj


def test_list_sessions_from_the_database(db):
    ids = [r.id for r in opencode.list_sessions(str(db))]
    assert ids == [
        "ses_projold00001",
        "ses_projnew00001",
    ]  # oldest first; no subagent child, no other project
    assert [r.id for r in opencode.list_sessions(str(db), since="2026-11-01")] == ["ses_projnew00001"]
    assert [r.id for r in opencode.list_sessions(str(db), session="ses_projold00001")] == ["ses_projold00001"]
    with pytest.raises(opencode.OpenCodeError):
        opencode.list_sessions(str(db), since="1 Nov")


def test_database_and_export_give_the_same_records(db):
    """The plugin reads the export, the backfill reads the database: same ids, so nothing is buffered twice."""
    doc = opencode.load_session(opencode.SessionRef("ses_projold00001", str(db)))
    from_db = opencode_transcript(doc)
    exp = variant("ses_projold00001", str(db), "September decision about bay labels.", 0)
    from_export = opencode_transcript(exp)
    assert [(r.id, r.role, r.text) for r in from_db.records] == [
        (r.id, r.role, r.text) for r in from_export.records
    ]
    assert from_db.path == from_export.path == "opencode:ses_projold00001"


def test_save_opencode_backfill_is_idempotent_and_skips_recall_turns(db, capsys):
    assert main(["save", "--opencode", "--no-flush", "--cwd", str(db)]) == 0
    out = capsys.readouterr().out
    assert out.count("(opencode)") == 2 and "0 already buffered" in out
    st = json.loads((next((db.parent / "home" / "wallets").iterdir()) / "state.json").read_text())
    text = json.dumps(st["buffer"])
    assert "September decision" in text and "November decision" in text
    assert "Subagent chatter" not in text and "Another project" not in text
    assert (
        "msa: memory tool" not in text and "wallet memory, 2026-11-16" not in text
    )  # recall-only answer dropped
    assert "SCANNER_PASSWORD" not in text  # .env output left out
    assert main(["save", "--opencode", "--no-flush", "--cwd", str(db)]) == 0
    again = capsys.readouterr().out
    assert again.count("0 new records") == 2


def test_backfill_after_the_plugin_adds_nothing(db, capsys):
    exp = variant("ses_projnew00001", str(db / "sub"), "November decision about the port.", 0)
    p = db / "export.json"
    p.write_text(json.dumps(exp))
    assert main(["save", "--no-flush", str(p)]) == 0  # what the plugin's export amounts to
    capsys.readouterr()
    assert main(["save", "--opencode", "--session", "ses_projnew00001", "--no-flush", "--cwd", str(db)]) == 0
    assert "0 new records" in capsys.readouterr().out


def test_redaction_applies_to_the_backfill(tmp_path, monkeypatch, capsys):
    key = "sk-" + "proj-" + "Q" * 8 + "x7Lm2Pz9" * 4
    proj = tmp_path / "p"
    proj.mkdir()
    path = tmp_path / "oc.db"
    make_db(
        path, [(variant("ses_secret000001", str(proj), f"vendor key {key}", 1795400000000), str(proj), None)]
    )
    monkeypatch.setenv("OPENCODE_DB", str(path))
    monkeypatch.setenv("ZGM_MEMORY_KEY", "k")
    assert main(["save", "--opencode", "--no-flush", "--cwd", str(proj)]) == 0
    assert "openai-key" in capsys.readouterr().out
    state = next((tmp_path / "home" / "wallets").iterdir()) / "state.json"
    assert key not in state.read_text()


def test_unknown_database_layout_falls_back_to_the_command(tmp_path, monkeypatch, capsys):
    proj = tmp_path / "p"
    proj.mkdir()
    bad = tmp_path / "v9.db"
    con = sqlite3.connect(bad)
    con.execute("CREATE TABLE something_else (x)")
    con.commit()
    con.close()
    monkeypatch.setenv("OPENCODE_DB", str(bad))
    monkeypatch.setenv("ZGM_MEMORY_KEY", "k")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd[1:])
        if cmd[1:3] == ["session", "list"]:
            body = [{"id": "ses_cli000000001", "directory": str(proj), "updated": 1795400000000}]
        else:
            body = variant("ses_cli000000001", str(proj), "From the command.", 1795400000000)
        return subprocess.CompletedProcess(cmd, 0, json.dumps(body).encode(), b"")

    monkeypatch.setattr("zgm_memory.opencode.subprocess.run", fake_run)
    assert main(["save", "--opencode", "--no-flush", "--cwd", str(proj)]) == 0
    assert "(opencode)" in capsys.readouterr().out
    assert calls[0][:2] == ["session", "list"] and calls[1] == [
        "session",
        "export",
        "ses_cli000000001",
        "--standalone",
    ]


def test_no_database_and_no_command_is_a_clear_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ZGM_MEMORY_KEY", "k")
    assert main(["save", "--opencode", "--cwd", str(tmp_path)]) == 1
    assert "could not run opencode" in capsys.readouterr().err


def test_since_and_session_filter_claude_sessions(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ZGM_MEMORY_KEY", "k")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    from zgm_memory.transcripts import claude_project_dir

    d = claude_project_dir(tmp_path)
    d.mkdir(parents=True)
    for name, mtime in (("aaa-old", time.mktime((2026, 9, 1, 0, 0, 0, 0, 0, -1))), ("bbb-new", time.time())):
        f = d / f"{name}.jsonl"
        f.write_text((FIXTURES / "claude_session.jsonl").read_text())
        os.utime(f, (mtime, mtime))
    assert main(["save", "--claude", "--since", "2026-11-01", "--no-flush"]) == 0
    out = capsys.readouterr().out
    assert "bbb-new.jsonl" in out and "aaa-old" not in out
    assert main(["save", "--claude", "--session", "aaa-old", "--no-flush"]) == 0
    assert "aaa-old.jsonl" in capsys.readouterr().out
    assert main(["save", "--since", "2026-11-01"]) == 1  # --since needs a backfill flag


def test_exported_file_still_reads_as_opencode():
    t = read_transcript(FIXTURES / "opencode_session.json")
    assert t.format == "opencode" and t.path == "opencode:ses_fixture0001abcd"


def test_hook_worker_reads_the_database_first(db, monkeypatch, capsys):
    monkeypatch.setattr("zgm_memory.opencode.subprocess.run", lambda *a, **k: pytest.fail("command used"))
    payload = {"opencode_session_id": "ses_projnew00001", "cwd": str(db)}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["hook-worker"]) == 0
    assert "ses_projnew00001 (opencode)" in capsys.readouterr().out
