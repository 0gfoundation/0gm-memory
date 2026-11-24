"""Agent hook entry point (Claude Code SessionEnd/PreCompact, Codex SessionEnd/PreCompact).

It runs inside the agent's hook budget (Claude Code gives SessionEnd hooks 1.5 s in total), so it does the minimum:
read the hook JSON, note it in the hook log, and hand it to a detached worker (`0gm-msa-memory hook-worker`) that
finds the transcript, resolves the key and saves. Only light standard-library modules are imported here, and the
hook always exits 0: a memory hook must never break the agent's session.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

LOG_NAME = "hook.log"
LOG_MAX_BYTES = 1_000_000


def data_root() -> Path:
    from msa_memory.config import data_root as _root  # config imports no network or third-party code

    return _root()


def log_path() -> Path:
    return data_root() / LOG_NAME


def _open_log() -> object:
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.stat().st_size > LOG_MAX_BYTES:
            os.replace(path, path.with_suffix(".log.1"))
    except OSError:
        pass
    return open(path, "a", encoding="utf-8")


def run(*, wait: bool = False) -> int:
    try:
        raw = sys.stdin.read()
    except (OSError, ValueError):
        raw = ""
    try:
        if os.environ.get("MSA_MEMORY_DISABLE", "").strip().lower() in {"1", "true", "yes", "on"}:
            return 0
        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        cwd = data.get("cwd") if isinstance(data.get("cwd"), str) else ""
        from msa_memory.config import find_ignore_file, parse_ignore

        ignore = find_ignore_file(cwd) if cwd else None
        if ignore and parse_ignore(ignore.read_text(encoding="utf-8", errors="replace")).opted_out:
            return 0  # the project opts out: start nothing
        with _open_log() as log:
            log.write(
                f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {data.get('hook_event_name') or 'hook'} "
                f"{data.get('transcript_path') or '(no transcript_path)'}\n"
            )
            log.flush()
            kwargs: dict = {"stdin": subprocess.PIPE, "stdout": log, "stderr": log}
            if cwd and os.path.isdir(cwd):
                kwargs["cwd"] = cwd
            if os.name == "nt":
                kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
            else:
                kwargs["start_new_session"] = True
            proc = subprocess.Popen([sys.executable, "-m", "msa_memory", "hook-worker"], **kwargs)
            try:
                proc.stdin.write(json.dumps(data).encode())  # type: ignore[union-attr]
                proc.stdin.close()  # type: ignore[union-attr]
            except OSError:
                pass
            if wait:
                proc.wait()
    except Exception as e:  # noqa: BLE001 - a hook must never break the agent's session
        print(f"0gm-msa-memory hook: {e}", file=sys.stderr)
    return 0
