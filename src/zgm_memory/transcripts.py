"""Read agent session transcripts into plain (role, text, date) records.

Formats, detected per file:
- ``claude-code``: Claude Code session JSONL (``~/.claude/projects/<project>/<session>.jsonl``).
- ``codex``: Codex CLI rollout JSONL (``~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl``), current and pre-2025 shapes.
- ``opencode``: an OpenCode session export (``opencode session export <id>``), one JSON document with ``info`` and
  ``messages``.
- ``plain``: JSONL lines of ``{"role": "user"|"assistant", "content": "...", "timestamp": "..."}``.

Tool calls become one line, tool results are cut short, and the result of any tool call that touched a sensitive
file (``.env``, keys, credentials, or a project's ``path:`` rules) is dropped entirely.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# Tool output that touched one of these is never kept, whatever the redactor would make of it.
SENSITIVE_GLOBS = (
    ".env", ".env.*", "*.env", ".envrc", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "id_rsa*",
    "id_ed25519*", "id_ecdsa*", "id_dsa*", ".netrc", ".npmrc", ".pypirc", ".git-credentials", "credentials",
    "credentials.json", "*credentials*.json", "service-account*.json", "secrets.*", "*.secret", "*.secrets",
    ".aws/credentials", "keystore", "*.kdbx", "wallet.json", "*.tfvars", "*.tfstate",
)  # fmt: skip
_PATH_KEYS = ("file_path", "path", "notebook_path", "filename", "file", "target_file", "paths")
_TOOL_CALL_CHARS = 400
_SKIP_USER_PREFIXES = (
    "<command-", "<local-command-", "<environment_context>", "<user_instructions>", "<INSTRUCTIONS>",
    "# AGENTS.md instructions", "<turn_aborted>", "<user_shell_command>", "Caveat: The messages below",
)  # fmt: skip
_STRIP_BLOCKS = re.compile(
    r"<(system-reminder|environment_context|user_instructions|command-message|command-name|command-args|"
    r"local-command-stdout|local-command-stderr)>.*?</\1>",
    re.S,
)


@dataclass
class Record:
    id: str
    role: str  # "user" or "assistant"
    text: str
    date: str = ""  # YYYY-MM-DD, or "" if unknown


@dataclass
class Transcript:
    path: str
    format: str
    cwd: str = ""
    session_id: str = ""
    records: list[Record] = field(default_factory=list)


def _is_sensitive_path(p: str, extra: Callable[[str], bool] | None = None) -> bool:
    if not p:
        return False
    norm = p.replace("\\", "/")
    name = norm.rsplit("/", 1)[-1]
    for g in SENSITIVE_GLOBS:
        if "/" in g:
            if norm.endswith(g):
                return True
        elif fnmatch.fnmatch(name, g):
            return True
    return bool(extra and extra(norm))


def _paths_in(value) -> Iterator[str]:
    """Candidate file paths in a tool call's input: path-like fields and the words of a shell command."""
    if isinstance(value, dict):
        for k, v in value.items():
            if k in _PATH_KEYS:
                if isinstance(v, str):
                    yield v
                elif isinstance(v, list):
                    yield from (x for x in v if isinstance(x, str))
            elif k in ("command", "cmd", "args", "pattern", "input", "patch"):
                yield from _paths_in(v)
    elif isinstance(value, list):
        for x in value:
            yield from _paths_in(x)
    elif isinstance(value, str):
        for word in re.split(r"[\s'\"`;|&<>()=]+", value):
            if word:
                yield word


def touches_sensitive(tool_input, extra: Callable[[str], bool] | None = None) -> bool:
    return any(_is_sensitive_path(p, extra) for p in _paths_in(tool_input))


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + " [...]"


def _clean(text: str) -> str:
    return _STRIP_BLOCKS.sub("", text).strip()


def _date(ts) -> str:
    if isinstance(ts, str) and re.match(r"\d{4}-\d{2}-\d{2}", ts):
        return ts[:10]
    return ""


# This package's own tools. Their calls and results are never saved: a memory lookup saved back into memory comes
# back in later lookups as if it were original work (seen in a real Codex session, 24 Nov 2026).
OWN_TOOLS = ("ask_memory", "memory_status", "save_session")
_OWN_NAME = re.compile(r"(?:^|_)(?:ask_memory|memory_status|save_session)$")
# Codex calls MCP tools from a script tool: `await tools.mcp__0gm_memory__ask_memory({...})`.
# and looks them up first: `ALL_TOOLS.filter(x => x.name.includes("ask_memory"))`.
# OpenCode's Code Mode: `await tools["0gm-memory"].ask_memory({...})`. Names from before the rename to 0gm-memory
# (`0gm-msa-memory`, `mcp__0gm_msa_memory__ask_memory`, Hermes `msa_ask_memory`) still count: old transcripts hold them.
_OWN_IN_INPUT = re.compile(
    r"(?:0gm|zgm|msa)[\w-]*memory(?:__|\\?[\"']\]\.|\.)(?:ask_memory|memory_status|save_session)\b"
    r"|\b(?:zgm|msa)_ask_memory\b"
    r"|[\"'](?:ask_memory|memory_status|save_session)[\"']"
)

# What our tools return: ask_memory's footer, memory_status's first line, save_session's buffer line, and our tool
# descriptions (Codex lists tool schemas from a script: `ALL_TOOLS.filter(x => x.name.includes("0gm_memory"))`).
_OWN_OUTPUT = re.compile(
    r"\[(?:msa|0GM-CMSA): memory tool |\bWallet [0-9a-f]{12} \(key from |Buffered locally, NOT yet in wallet memory"
    r"|long-term memory \((?:a 0GM-MSA wallet|0GM-CMSA memory)"
)


def is_own_tool(name: str | None, tool_input=None) -> bool:
    """True for a call to ask_memory / memory_status / save_session from this package, under any agent's naming
    (`mcp__plugin_0gm-memory_0gm-memory__ask_memory`, `mcp__0gm_memory__ask_memory`, Hermes
    `zgm_ask_memory`) and the names from before the rename (`0gm-msa-memory`, `msa_ask_memory`), including a script
    tool whose input calls one."""
    n = (name or "").strip()
    if n and _OWN_NAME.search(n) and (any(s in n.lower() for s in ("0gm", "zgm", "msa")) or n in OWN_TOOLS):
        return True
    if tool_input is None:
        return False
    text = tool_input if isinstance(tool_input, str) else json.dumps(tool_input, ensure_ascii=False)
    return bool(_OWN_IN_INPUT.search(text))


class _Reader:
    def __init__(self, tool_result_chars: int, path_ignored: Callable[[str], bool] | None):
        self.limit = tool_result_chars
        self.path_ignored = path_ignored
        self.sensitive_calls: set[str] = set()
        self.own_calls: set[str] = set()
        # Turns: [records as (record, text_only, call_id), our tool calls, other tools' call ids].
        # A turn starts at each real user message.
        self.turns: list[list] = [[[], 0, set()]]

    # ---------- turns ----------

    def new_turn(self) -> None:
        self.turns.append([[], 0, set()])

    def add(self, rec: Record, *, text_only: bool, call_id: str = "") -> None:
        self.turns[-1][0].append((rec, text_only, call_id))

    def records(self) -> list[Record]:
        """All records, minus the assistant text of recall-only turns: turns whose only tool calls were this
        package's own. That text restates memory quotes, so saving it would echo old answers back later."""
        out = []
        for recs, own, other in self.turns:
            recall_only = own and not other
            out.extend(
                r for r, text_only, _ in recs if not (recall_only and r.role == "assistant" and text_only)
            )
        return out

    def own_call(self, call_id: str, name: str | None, tool_input) -> bool:
        """Record a call to one of our tools (dropped, with its result). False for any other tool."""
        if is_own_tool(name, tool_input):
            self.own_calls.add(call_id)
            self.turns[-1][1] += 1
            return True
        self.turns[-1][2].add(call_id)
        return False

    def _reclassify_own(self, call_id: str) -> None:
        """A call that looked like another tool returned our tool's output (Codex polls a running script with a
        separate `wait` call): drop the call too and count it as ours."""
        self.own_calls.add(call_id)
        for turn in reversed(self.turns):
            if call_id in turn[2]:
                turn[2].discard(call_id)
                turn[1] += 1
                turn[0][:] = [x for x in turn[0] if x[2] != call_id]
                return

    def tool_call(self, call_id: str, name: str, tool_input) -> str:
        if touches_sensitive(tool_input, self.path_ignored):
            self.sensitive_calls.add(call_id)
        if isinstance(tool_input, str):
            try:
                tool_input = json.loads(tool_input)
            except ValueError:
                pass
        shown = tool_input if isinstance(tool_input, str) else json.dumps(tool_input, ensure_ascii=False)
        return f"[tool call {name}: {_clip(shown, _TOOL_CALL_CHARS)}]"

    def tool_result(self, call_id: str, content) -> str:
        if call_id in self.own_calls:
            return ""
        if isinstance(content, list):
            content = " ".join(x.get("text", "") for x in content if isinstance(x, dict))
        elif not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        if _OWN_OUTPUT.search(content):
            self._reclassify_own(call_id)
            return ""
        if call_id in self.sensitive_calls:
            return "[tool result omitted: sensitive file]"
        return f"[tool result: {_clip(content, self.limit)}]"


# ---------- Claude Code ----------


def _claude_text(content, rd: _Reader) -> tuple[str, bool]:
    """The message text, and whether it is plain text (no tool call or result)."""
    if isinstance(content, str):
        return content, True
    parts, text_only = [], True
    for b in content or []:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "text":
            parts.append(b.get("text", ""))
        elif t == "tool_use":
            text_only = False
            if not rd.own_call(b.get("id", ""), b.get("name"), b.get("input")):
                parts.append(rd.tool_call(b.get("id", ""), b.get("name", "?"), b.get("input")))
        elif t == "tool_result":
            text_only = False
            parts.append(rd.tool_result(b.get("tool_use_id", ""), b.get("content")))
        # thinking, image and document blocks are left out
    return "\n".join(p for p in parts if p), text_only


def _is_real_user_turn(content) -> bool:
    """A user message the person typed, as opposed to one that only carries tool results."""
    if isinstance(content, str):
        return True
    return any(isinstance(b, dict) and b.get("type") == "text" for b in content or [])


def _read_claude(lines: list[dict], t: Transcript, rd: _Reader) -> None:
    for i, d in enumerate(lines):
        if not t.cwd and d.get("cwd"):
            t.cwd = d["cwd"]
        if not t.session_id and d.get("sessionId"):
            t.session_id = d["sessionId"]
        if d.get("type") not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta"):
            continue
        if d.get("isCompactSummary") or d.get("isVisibleInTranscriptOnly"):
            continue
        m = d.get("message") or {}
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        content = m.get("content")
        raw, text_only = _claude_text(content, rd)
        text = _clean(raw)
        if (
            role == "user"
            and _is_real_user_turn(content)
            and text
            and not text.startswith(_SKIP_USER_PREFIXES)
        ):
            rd.new_turn()
        if not text or (role == "user" and text.startswith(_SKIP_USER_PREFIXES)):
            continue
        rd.add(
            Record(d.get("uuid") or f"line{i}", role, text, _date(d.get("timestamp"))), text_only=text_only
        )


# ---------- Codex ----------


def _codex_text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(
        b.get("text", "")
        for b in content or []
        if isinstance(b, dict) and b.get("type") in ("input_text", "output_text", "text")
    )


def _read_codex(lines: list[dict], t: Transcript, rd: _Reader) -> None:
    for i, d in enumerate(lines):
        # Current rollouts wrap every item: {"timestamp", "type", "payload"}. Older ones are bare items.
        if "payload" in d and isinstance(d["payload"], dict):
            kind, p, ts = d.get("type"), d["payload"], d.get("timestamp")
        else:
            kind, p, ts = "response_item", d, d.get("timestamp")
        if kind == "session_meta" or (kind == "response_item" and "instructions" in p and "type" not in p):
            t.cwd = t.cwd or p.get("cwd", "")
            t.session_id = t.session_id or p.get("id", "") or p.get("session_id", "")
            continue
        if kind == "turn_context":
            t.cwd = t.cwd or p.get("cwd", "")
            continue
        if kind != "response_item":
            continue  # event_msg duplicates the response items; world_state and token records are not conversation
        rid = p.get("id") or f"line{i}"
        typ = p.get("type")
        if typ == "message":
            role = p.get("role")
            if role not in ("user", "assistant"):
                continue
            text = _clean(_codex_text(p.get("content")))
            if not text or (role == "user" and text.startswith(_SKIP_USER_PREFIXES)):
                continue
            if role == "user":
                rd.new_turn()
            rd.add(Record(rid, role, text, _date(ts)), text_only=True)
        elif typ in ("function_call", "custom_tool_call", "local_shell_call"):
            args = p.get("arguments", p.get("input", p.get("action")))
            call_id = p.get("call_id", rid)
            if rd.own_call(call_id, p.get("name"), args):
                continue
            line = rd.tool_call(call_id, p.get("name") or typ, args)
            rd.add(Record(rid, "assistant", line, _date(ts)), text_only=False, call_id=call_id)
        elif typ in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
            out = p.get("output")
            if isinstance(out, str):
                try:
                    parsed = json.loads(out)
                    if isinstance(parsed, dict) and "output" in parsed:
                        out = parsed["output"]
                except ValueError:
                    pass
            elif isinstance(out, dict):
                out = out.get("content", out)
            res = rd.tool_result(p.get("call_id", ""), out)
            if res:
                rd.add(Record(rid, "user", res, _date(ts)), text_only=False)
        # reasoning, web_search_call and other items are left out


# ---------- OpenCode ----------


def _ms_date(ms) -> str:
    if isinstance(ms, (int, float)) and ms > 0:
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    return ""


def _read_opencode(doc: dict, t: Transcript, rd: _Reader) -> None:
    info = doc.get("info") or {}
    t.session_id = str(info.get("id") or "")
    t.cwd = str((info.get("location") or {}).get("directory") or "")
    for m in doc.get("messages") or []:
        if not isinstance(m, dict):
            continue
        mid, kind = str(m.get("id") or ""), m.get("type")
        date = _ms_date((m.get("time") or {}).get("created"))
        if kind == "user":
            text = _clean(str(m.get("text") or ""))
            if text:
                rd.new_turn()
                rd.add(Record(mid, "user", text, date), text_only=True)
        elif kind == "assistant":
            parts: list[str] = []
            for i, c in enumerate(m.get("content") or []):
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "text" and c.get("text"):
                    parts.append(c["text"])
                elif c.get("type") == "tool":
                    state = c.get("state") or {}
                    call_id, name, args = str(c.get("id") or f"{mid}:{i}"), c.get("name"), state.get("input")
                    if rd.own_call(call_id, name, args):
                        continue
                    parts.append(rd.tool_call(call_id, name or "?", args))
                    # Ids from the call id, not the part's position, so the database and the export (which may
                    # list parts differently) give the same ids and a session is never buffered twice.
                    rd.add(
                        Record(f"{mid}:{call_id}:c", "assistant", "\n".join(parts), date),
                        text_only=False,
                        call_id=call_id,
                    )
                    parts = []
                    out = state.get("content") if "content" in state else state.get("output")
                    res = rd.tool_result(call_id, out if out is not None else "")
                    if res:
                        rd.add(
                            Record(f"{mid}:{call_id}:r", "user", res, date), text_only=False, call_id=call_id
                        )
                # reasoning, files and other parts are left out
            text = _clean("\n".join(parts))
            if text:
                rd.add(Record(f"{mid}:t", "assistant", text, date), text_only=True)
        # idle, synthetic and other message types are not conversation


# ---------- plain ----------


def _read_plain(lines: list[dict], t: Transcript, rd: _Reader) -> None:
    for i, d in enumerate(lines):
        role = d.get("role")
        if role not in ("user", "assistant"):
            continue
        content = d.get("content")
        text = _clean(content if isinstance(content, str) else _claude_text(content, rd)[0])
        if text:
            rd.add(
                Record(str(d.get("id") or f"line{i}"), role, text, _date(d.get("timestamp"))), text_only=True
            )


def detect_format(lines: list[dict]) -> str:
    for d in lines[:50]:
        if "sessionId" in d or (
            "message" in d and d.get("type") in ("user", "assistant", "summary", "system")
        ):
            return "claude-code"
        if d.get("type") in ("session_meta", "response_item", "turn_context", "event_msg"):
            return "codex"
        if d.get("type") in ("message", "function_call", "reasoning") or ("instructions" in d and "id" in d):
            return "codex"
    for d in lines[:50]:
        if d.get("role") in ("user", "assistant"):
            return "plain"
    return "unknown"


def opencode_transcript(
    doc: dict, *, tool_result_chars: int = 1500, path_ignored: Callable[[str], bool] | None = None
) -> Transcript:
    """An OpenCode session (export shape). Its source key is `opencode:<session id>` however it was read (the
    plugin, `save --opencode` from the database, or an exported file), so saving it again adds only new messages."""
    sid = str((doc.get("info") or {}).get("id") or "")
    t = Transcript(path=f"opencode:{sid}" if sid else "opencode:unknown", format="opencode")
    rd = _Reader(tool_result_chars, path_ignored)
    _read_opencode(doc, t, rd)
    t.records = rd.records()
    return t


def _load_json_document(path: Path) -> dict | None:
    """An OpenCode session export: one JSON object with `info` and `messages`. None for anything else."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = f.read(1)
            while head and head.isspace():
                head = f.read(1)
            if head != "{":
                return None
            f.seek(0)
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    if isinstance(doc, dict) and isinstance(doc.get("messages"), list) and isinstance(doc.get("info"), dict):
        return doc
    return None


def _load_jsonl(path: Path) -> list[dict]:
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue  # a partly written last line while the agent is still running
            if isinstance(d, dict):
                out.append(d)
    return out


def read_transcript(
    path: str | os.PathLike[str],
    *,
    tool_result_chars: int = 1500,
    path_ignored: Callable[[str], bool] | None = None,
) -> Transcript:
    p = Path(path).expanduser()
    doc = _load_json_document(p)
    lines = [] if doc is not None else _load_jsonl(p)
    fmt = "opencode" if doc is not None else detect_format(lines)
    t = Transcript(path=str(p.resolve()), format=fmt)
    rd = _Reader(tool_result_chars, path_ignored)
    if fmt == "opencode":
        return opencode_transcript(doc, tool_result_chars=tool_result_chars, path_ignored=path_ignored)
    if fmt == "claude-code":
        _read_claude(lines, t, rd)
    elif fmt == "codex":
        _read_codex(lines, t, rd)
    elif fmt == "plain":
        _read_plain(lines, t, rd)
    else:
        raise ValueError(f"{p.name}: not a Claude Code, Codex or plain JSONL transcript")
    t.records = rd.records()
    return t


# ---------- finding sessions on disk ----------


def claude_project_dir(cwd: str | os.PathLike[str]) -> Path:
    """Claude Code keeps a project's sessions under ~/.claude/projects/<cwd with every non-alphanumeric as ->."""
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(Path(cwd).expanduser().resolve()))
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return base / "projects" / slug


def claude_sessions(cwd: str | os.PathLike[str]) -> list[Path]:
    d = claude_project_dir(cwd)
    return sorted(d.glob("*.jsonl"), key=lambda p: p.stat().st_mtime) if d.is_dir() else []


def codex_sessions(cwd: str | os.PathLike[str]) -> list[Path]:
    """Codex rollouts whose recorded working directory is `cwd` (or inside it), oldest first."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    want = os.path.normcase(str(Path(cwd).expanduser().resolve()))  # case-insensitive on Windows
    found = []
    for f in (home / "sessions").rglob("rollout-*.jsonl"):
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for _, line in zip(range(5), fh, strict=False):
                    d = json.loads(line)
                    p = d.get("payload", d) if isinstance(d.get("payload"), dict) else d
                    c = p.get("cwd")
                    if c:
                        c = os.path.normcase(c)
                        if c == want or c.startswith(want.rstrip(os.sep) + os.sep):
                            found.append(f)
                        break
        except (OSError, ValueError):
            continue
    return sorted(found, key=lambda p: p.stat().st_mtime)
