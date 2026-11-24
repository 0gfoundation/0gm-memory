"""Command line: `0gm-msa-memory serve | save | ask | status | hook | forget`."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from msa_memory import __version__
from msa_memory.client import RouterError
from msa_memory.config import ConfigError, Settings, data_root, disabled_globally, load_project_rules
from msa_memory.memory import Memory, MemoryError_
from msa_memory.transcripts import claude_sessions, codex_sessions

CLEAR_MARKER = "<<MSA_CLEAR_MEMORY>>"


def _memory(cwd: str | None = None) -> Memory:
    return Memory(Settings.from_env(), rules=load_project_rules(cwd or os.getcwd()))


# ---------- serve ----------


def cmd_serve(_: argparse.Namespace) -> int:
    from msa_memory.mcp_server import Server

    def ask(a: dict) -> str:
        return _memory().ask(str(a.get("query", ""))).render()

    def save(a: dict) -> str:
        path = str(a.get("transcript_path", "")).strip()
        if not path:
            raise MemoryError_("transcript_path is required")
        return _memory().save_transcript(path, rules=None)

    def status(_: dict) -> str:
        return _memory().status_text()

    # Settings are read per call, so tools/list works before a key is set and a fixed key needs no restart.
    Server({"ask_memory": ask, "save_session": save, "memory_status": status}).serve()
    return 0


# ---------- save / ask / status ----------


def cmd_save(a: argparse.Namespace) -> int:
    cwd = a.cwd or os.getcwd()
    paths = [Path(p) for p in a.paths]
    if a.claude:
        paths += claude_sessions(cwd)
    if a.codex:
        paths += codex_sessions(cwd)
    if not paths:
        print("Nothing to save: give transcript paths, or --claude / --codex for this folder's sessions.")
        return 1
    if disabled_globally():
        print("Skipped: MSA_MEMORY_DISABLE=1.")
        return 0
    mem = _memory(cwd)
    for p in paths:
        try:
            print(
                mem.save_transcript(p, rules=load_project_rules(cwd) if a.cwd else None, flush=not a.no_flush)
            )
        except (ValueError, MemoryError_) as e:
            print(f"{p}: {e}", file=sys.stderr)
    return 0


def cmd_ask(a: argparse.Namespace) -> int:
    print(_memory().ask(" ".join(a.query)).render())
    return 0


def cmd_status(a: argparse.Namespace) -> int:
    mem = _memory()
    print(json.dumps(mem.status(), indent=2) if a.json else mem.status_text())
    return 0


# ---------- hook ----------


def _hook_log_dir() -> Path:
    try:
        d = Settings.from_env().wallet_dir
    except ConfigError:
        d = data_root()
    d.mkdir(parents=True, exist_ok=True)
    return d


def cmd_hook(a: argparse.Namespace) -> int:
    """Agent hook (Claude Code SessionEnd/PreCompact, Codex SessionEnd/PreCompact). Reads the hook JSON on stdin and
    saves its transcript in a detached process, so the agent is never held up. Always exits 0."""
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
    except ValueError:
        data = {}
    try:
        if disabled_globally():
            return 0
        path = data.get("transcript_path") or ""
        cwd = data.get("cwd") or os.getcwd()
        if not path:  # Codex may send null; fall back to its newest rollout for this folder
            found = codex_sessions(cwd)
            path = str(found[-1]) if found else ""
        if not path:
            return 0
        if load_project_rules(cwd).opted_out:
            return 0
        logd = _hook_log_dir()
        cmd = [sys.executable, "-m", "msa_memory", "save", "--cwd", cwd, path]
        with open(logd / "hook.log", "a", encoding="utf-8") as log:
            log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {data.get('hook_event_name', 'hook')} {path}\n")
            log.flush()
            kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log, "cwd": cwd}
            if os.name == "nt":
                kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
            else:
                kwargs["start_new_session"] = True
            if a.wait:
                subprocess.run(cmd, check=False, **kwargs)
            else:
                subprocess.Popen(cmd, **kwargs)
    except Exception as e:  # noqa: BLE001 - a hook must never break the agent's session
        print(f"0gm-msa-memory hook: {e}", file=sys.stderr)
    return 0


# ---------- forget ----------


def cmd_forget(a: argparse.Namespace) -> int:
    s = Settings.from_env()
    if a.wallet:
        print(
            f"This deletes EVERY memory in wallet {s.wallet} on the 0G server, from all projects and machines using "
            "it. It cannot be undone."
        )
        if a.yes != s.wallet:
            print(f"To confirm, run again with --yes {s.wallet}")
            return 1
        mem = Memory(s)
        r = mem.client.chat(
            s.model, [{"role": "user", "content": CLEAR_MARKER}], max_tokens=200, timeout=s.ask_timeout
        )
        mem.store.log({"event": "wallet_cleared", "reply": r.text[:200]})
        print(f"Server reply: {r.text}")
    if a.local or a.wallet:
        if s.wallet_dir.exists():
            shutil.rmtree(s.wallet_dir)
        print(f"Deleted local state for wallet {s.wallet}: {s.wallet_dir}")
    if not (a.local or a.wallet):
        print(
            "Say what to forget: --local (this machine's buffer and logs) and/or --wallet (all server memory)."
        )
        return 1
    return 0


# ---------- main ----------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="0gm-msa-memory",
        description="Long-term memory for coding agents in a 0GM-MSA wallet. Run without a command to serve MCP.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("serve", help="run the MCP server on stdin/stdout (the default)").set_defaults(
        fn=cmd_serve
    )

    sp = sub.add_parser(
        "save", help="buffer transcripts and save to wallet memory when the buffer is big enough"
    )
    sp.add_argument("paths", nargs="*", help="transcript JSONL files")
    sp.add_argument("--claude", action="store_true", help="also every Claude Code session for this folder")
    sp.add_argument("--codex", action="store_true", help="also every Codex session for this folder")
    sp.add_argument("--cwd", help="project folder (default: the current one)")
    sp.add_argument("--no-flush", action="store_true", help="buffer only, send nothing")
    sp.set_defaults(fn=cmd_save)

    ap = sub.add_parser("ask", help="ask memory for dated verbatim quotes about a question")
    ap.add_argument("query", nargs="+")
    ap.set_defaults(fn=cmd_ask)

    st = sub.add_parser("status", help="what is buffered and saved; no network call")
    st.add_argument("--json", action="store_true")
    st.set_defaults(fn=cmd_status)

    hp = sub.add_parser(
        "hook", help="for agent hooks: read hook JSON on stdin, save its transcript in the background"
    )
    hp.add_argument("event", nargs="?", help="ignored; the event name comes from the hook JSON")
    hp.add_argument("--wait", action="store_true", help="save in the foreground (for testing)")
    hp.set_defaults(fn=cmd_hook)

    fp = sub.add_parser("forget", help="delete local state and/or every memory in the wallet")
    fp.add_argument("--local", action="store_true", help="delete this machine's buffer, index and logs")
    fp.add_argument("--wallet", action="store_true", help="delete ALL memories in the wallet on the server")
    fp.add_argument("--yes", metavar="WALLET_ID", help="confirm --wallet by repeating the wallet id")
    fp.set_defaults(fn=cmd_forget)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    fn = getattr(args, "fn", cmd_serve)
    try:
        return fn(args)
    except (ConfigError, MemoryError_) as e:
        print(f"0gm-msa-memory: {e}", file=sys.stderr)
        return 2
    except RouterError as e:
        print(f"0gm-msa-memory: request failed: {e}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        return 130
