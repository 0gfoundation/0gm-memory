"""OpenCode sessions: find a project's sessions and load them in the shape of `opencode session export`.

OpenCode keeps sessions in a SQLite database (`opencode.db` in its data folder). This reads it directly, read-only:
`session_v2` (one row per session), `session_message` (user and assistant messages, JSON `data`) and `session_part`
(an assistant message's parts, JSON `data` in the same shape as the export's `content`). If the database is missing
or its layout is not the one known here, it falls back to the `opencode` command (`session list`, `session export`),
which is slower but follows OpenCode's public format.

Database location: OPENCODE_DB if set, else `$XDG_DATA_HOME/opencode/opencode.db` (default `~/.local/share`), and on
Windows also `%LOCALAPPDATA%\\opencode\\opencode.db`.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SESSION_ID = re.compile(r"ses_[A-Za-z0-9]{6,64}")


class OpenCodeError(Exception):
    """OpenCode's sessions could not be read. The message is safe to show."""


@dataclass
class SessionRef:
    id: str
    directory: str
    updated_ms: int = 0


def db_candidates() -> list[Path]:
    if os.environ.get("OPENCODE_DB", "").strip():
        return [Path(os.environ["OPENCODE_DB"]).expanduser()]
    data = os.environ.get("XDG_DATA_HOME", "").strip() or str(Path.home() / ".local" / "share")
    out = [Path(data) / "opencode" / "opencode.db"]
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        out.append(Path(os.environ["LOCALAPPDATA"]) / "opencode" / "opencode.db")
    return out


def db_path() -> Path | None:
    return next((p for p in db_candidates() if p.is_file()), None)


def _norm(p: str) -> str:
    try:
        p = str(Path(p).expanduser().resolve())
    except OSError:
        pass
    return os.path.normcase(p)


def _in_project(directory: str, cwd: str) -> bool:
    d, want = _norm(directory), _norm(cwd)
    return d == want or d.startswith(want.rstrip(os.sep) + os.sep)


def _since_ms(since: str | None) -> int:
    if not since:
        return 0
    try:
        return int(datetime.strptime(since, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
    except ValueError as e:
        raise OpenCodeError(f"--since must be YYYY-MM-DD, got {since!r}") from e


def _connect(db: Path) -> sqlite3.Connection:
    # Read-only, so a running OpenCode is never disturbed and the file is never created or changed.
    uri = db.resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


# ---------- listing ----------


def list_sessions(cwd: str, *, since: str | None = None, session: str | None = None) -> list[SessionRef]:
    """Top-level sessions (not subagent children) whose directory is `cwd` or below it, oldest first."""
    floor = _since_ms(since)
    db = db_path()
    refs: list[SessionRef] | None = None
    if db is not None:
        try:
            with contextlib.closing(_connect(db)) as con:
                rows = con.execute(
                    "SELECT id, directory, COALESCE(time_updated, time_created, 0) AS updated FROM session_v2 "
                    "WHERE parent_id IS NULL OR parent_id = ''"
                ).fetchall()
            refs = [SessionRef(r["id"], r["directory"] or "", int(r["updated"] or 0)) for r in rows]
        except sqlite3.Error:
            refs = None  # unknown layout or locked: use the command instead
    if refs is None:
        refs = _list_with_cli(cwd)
    out = [
        r
        for r in refs
        if _in_project(r.directory, cwd) and r.updated_ms >= floor and (not session or r.id == session)
    ]
    return sorted(out, key=lambda r: r.updated_ms)


def _opencode_bin() -> str:
    from zgm_memory.config import env

    exe = env("ZGM_MEMORY_OPENCODE_BIN") or shutil.which("opencode")
    if not exe:
        raise OpenCodeError(
            "OpenCode's database was not found and the opencode command is not on PATH "
            "(set OPENCODE_DB or ZGM_MEMORY_OPENCODE_BIN)"
        )
    return exe


def _run(args: list[str], cwd: str | None) -> bytes:
    try:
        out = subprocess.run(
            [_opencode_bin(), *args, "--standalone"],
            cwd=cwd if cwd and os.path.isdir(cwd) else None,
            capture_output=True,
            timeout=120,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise OpenCodeError(f"could not run opencode: {e}") from e
    if out.returncode != 0:
        err = out.stderr.decode(errors="replace")[:300]
        raise OpenCodeError(f"opencode {' '.join(args[:2])} failed ({out.returncode}): {err}")
    return out.stdout


def _list_with_cli(cwd: str) -> list[SessionRef]:
    try:
        rows = json.loads(
            _run(["session", "list", "--format", "json", "--max-count", "100000"], cwd) or b"[]"
        )
    except ValueError as e:
        raise OpenCodeError(f"opencode session list returned something other than JSON: {e}") from e
    return [
        SessionRef(
            str(r.get("id")), str(r.get("directory") or ""), int(r.get("updated") or r.get("created") or 0)
        )
        for r in rows
        if isinstance(r, dict) and r.get("id")
    ]


# ---------- loading ----------


def load_session(ref: SessionRef) -> dict:
    """The session as `opencode session export` prints it: {"info": {...}, "messages": [...]}."""
    db = db_path()
    if db is not None:
        try:
            return _load_from_db(db, ref)
        except (sqlite3.Error, ValueError, KeyError):
            pass  # fall through to the command
    return export(ref.id, ref.directory)


def export(session_id: str, cwd: str | None) -> dict:
    if not SESSION_ID.fullmatch(session_id):
        raise OpenCodeError(f"not an OpenCode session id: {session_id!r}")
    try:
        doc = json.loads(_run(["session", "export", session_id], cwd))
    except ValueError as e:
        raise OpenCodeError(f"opencode session export returned something other than JSON: {e}") from e
    if not (isinstance(doc, dict) and isinstance(doc.get("messages"), list)):
        raise OpenCodeError("opencode session export returned an unexpected document")
    return doc


def _load_from_db(db: Path, ref: SessionRef) -> dict:
    with contextlib.closing(_connect(db)) as con:
        s = con.execute(
            "SELECT id, directory, title, time_created FROM session_v2 WHERE id = ?", (ref.id,)
        ).fetchone()
        if s is None:
            raise KeyError(ref.id)
        msgs = con.execute(
            "SELECT id, type, data, time_created FROM session_message WHERE session_id = ? "
            "ORDER BY seq, time_created, id",
            (ref.id,),
        ).fetchall()
        parts: dict[str, list] = {}
        for p in con.execute(
            "SELECT message_id, data FROM session_part WHERE session_id = ? ORDER BY message_id, ordinal",
            (ref.id,),
        ):
            parts.setdefault(p["message_id"], []).append(json.loads(p["data"]))
    messages = []
    for m in msgs:
        data = json.loads(m["data"] or "{}")
        data.setdefault("time", {"created": m["time_created"]})
        data.update(id=m["id"], type=m["type"])
        if m["type"] == "assistant":
            data["content"] = (data.get("content") or []) + parts.get(m["id"], [])
        messages.append(data)
    info = {
        "id": s["id"],
        "title": s["title"],
        "time": {"created": s["time_created"]},
        "location": {"directory": s["directory"]},
    }
    return {"info": info, "messages": messages}
