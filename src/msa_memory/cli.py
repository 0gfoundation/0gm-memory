"""Command line: `0gm-msa-memory serve | save | ask | status | hook | forget`."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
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
    bad = 0
    for p in paths:
        try:
            print(
                mem.save_transcript(p, rules=load_project_rules(cwd) if a.cwd else None, flush=not a.no_flush)
            )
        except (ValueError, MemoryError_) as e:
            print(f"{p}: {e}", file=sys.stderr)
            bad += 1
    if mem.flush_failed:
        print("0gm-msa-memory: saving to wallet memory failed; the buffer was kept.", file=sys.stderr)
        return 3
    return 1 if bad else 0


def cmd_ask(a: argparse.Namespace) -> int:
    print(_memory().ask(" ".join(a.query)).render())
    return 0


def cmd_status(a: argparse.Namespace) -> int:
    from msa_memory.hook import log_path

    mem = _memory()
    if a.json:
        print(json.dumps({**mem.status(), "hook_log": str(log_path())}, indent=2))
    else:
        print(mem.status_text() + f"\nHook log: {log_path()}")
    return 0


# ---------- hook ----------


def opencode_export(session_id: str, cwd: str) -> Path:
    """Export an OpenCode session to a file in the data folder with `opencode session export <id> --standalone`
    (a private server reading OpenCode's database, so it works whether or not a background service runs).
    MSA_MEMORY_OPENCODE_BIN names the binary if `opencode` is not on PATH."""
    if not re.fullmatch(r"ses_[A-Za-z0-9]{6,64}", session_id):
        raise ValueError(f"not an OpenCode session id: {session_id!r}")
    exe = os.environ.get("MSA_MEMORY_OPENCODE_BIN") or shutil.which("opencode")
    if not exe:
        raise ValueError("the opencode command is not on PATH (set MSA_MEMORY_OPENCODE_BIN)")
    out = subprocess.run(
        [exe, "session", "export", session_id, "--standalone"],
        cwd=cwd if os.path.isdir(cwd) else None,
        capture_output=True,
        timeout=120,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    if out.returncode != 0:
        raise ValueError(
            f"opencode session export failed ({out.returncode}): {out.stderr.decode(errors='replace')[:300]}"
        )
    d = data_root() / "opencode"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{session_id}.json"  # a stable name: re-saving the same session adds only its new messages
    path.write_bytes(out.stdout)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    return path


def cmd_hook(a: argparse.Namespace) -> int:
    """Agent hook. Reads the hook JSON on stdin, logs it and starts a detached worker; always exits 0."""
    from msa_memory.hook import run

    return run(wait=a.wait)


def cmd_hook_worker(_: argparse.Namespace) -> int:
    """The detached half of `hook`: find the transcript, check opt-out, resolve the key and save. Its output goes to
    the hook log."""
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        data = {}
    if not isinstance(data, dict) or disabled_globally():
        return 0
    path = data.get("transcript_path") or ""
    cwd = data.get("cwd") or os.getcwd()
    oc_session = data.get("opencode_session_id") or ""
    if (
        not path and oc_session
    ):  # OpenCode keeps sessions in a database: export this one, save it, delete the copy
        rules = load_project_rules(cwd)
        if rules.opted_out:
            print(f"hook: skipped, {rules.root} opts out of memory")
            return 0
        exported = None
        try:
            exported = opencode_export(str(oc_session), cwd)
            print(_memory(cwd).save_transcript(exported, rules=rules), flush=True)
        except (ConfigError, ValueError, MemoryError_, OSError, subprocess.SubprocessError) as e:
            print(f"hook: opencode session {oc_session}: {e}", flush=True)
            return 1
        finally:
            if exported is not None:
                with contextlib.suppress(OSError):
                    exported.unlink()
        return 0
    if not path:  # Codex may send null; fall back to its newest rollout for this folder
        found = codex_sessions(cwd)
        path = str(found[-1]) if found else ""
    if not path:
        print("hook: no transcript to save")
        return 0
    rules = load_project_rules(cwd)
    if rules.opted_out:
        print(f"hook: skipped, {rules.root} opts out of memory")
        return 0
    try:
        print(_memory(cwd).save_transcript(path, rules=rules), flush=True)
    except (ConfigError, ValueError, MemoryError_) as e:
        print(f"hook: {path}: {e}", flush=True)
        return 1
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
    sub.add_parser("hook-worker", help=argparse.SUPPRESS).set_defaults(fn=cmd_hook_worker)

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
