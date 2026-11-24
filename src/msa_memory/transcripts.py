"""Read agent session transcripts into plain (role, text, date) records.

Formats, detected per file:
- ``claude-code``: Claude Code session JSONL (``~/.claude/projects/<project>/<session>.jsonl``).
- ``codex``: Codex CLI rollout JSONL (``~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl``), current and pre-2025 shapes.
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


class _Reader:
    def __init__(self, tool_result_chars: int, path_ignored: Callable[[str], bool] | None):
        self.limit = tool_result_chars
        self.path_ignored = path_ignored
        self.sensitive_calls: set[str] = set()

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
        if call_id in self.sensitive_calls:
            return "[tool result omitted: sensitive file]"
        if isinstance(content, list):
            content = " ".join(x.get("text", "") for x in content if isinstance(x, dict))
        elif not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        return f"[tool result: {_clip(content, self.limit)}]"


# ---------- Claude Code ----------


def _claude_text(content, rd: _Reader) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for b in content or []:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "text":
            parts.append(b.get("text", ""))
        elif t == "tool_use":
            parts.append(rd.tool_call(b.get("id", ""), b.get("name", "?"), b.get("input")))
        elif t == "tool_result":
            parts.append(rd.tool_result(b.get("tool_use_id", ""), b.get("content")))
        # thinking, image and document blocks are left out
    return "\n".join(p for p in parts if p)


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
        text = _clean(_claude_text(m.get("content"), rd))
        if not text or (role == "user" and text.startswith(_SKIP_USER_PREFIXES)):
            continue
        t.records.append(Record(d.get("uuid") or f"line{i}", role, text, _date(d.get("timestamp"))))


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
            t.records.append(Record(rid, role, text, _date(ts)))
        elif typ in ("function_call", "custom_tool_call", "local_shell_call"):
            args = p.get("arguments", p.get("input", p.get("action")))
            line = rd.tool_call(p.get("call_id", rid), p.get("name") or typ, args)
            t.records.append(Record(rid, "assistant", line, _date(ts)))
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
            t.records.append(Record(rid, "user", rd.tool_result(p.get("call_id", ""), out), _date(ts)))
        # reasoning, web_search_call and other items are left out


# ---------- plain ----------


def _read_plain(lines: list[dict], t: Transcript, rd: _Reader) -> None:
    for i, d in enumerate(lines):
        role = d.get("role")
        if role not in ("user", "assistant"):
            continue
        content = d.get("content")
        text = _clean(content if isinstance(content, str) else _claude_text(content, rd))
        if text:
            t.records.append(Record(str(d.get("id") or f"line{i}"), role, text, _date(d.get("timestamp"))))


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
    lines = _load_jsonl(p)
    fmt = detect_format(lines)
    t = Transcript(path=str(p.resolve()), format=fmt)
    rd = _Reader(tool_result_chars, path_ignored)
    if fmt == "claude-code":
        _read_claude(lines, t, rd)
    elif fmt == "codex":
        _read_codex(lines, t, rd)
    elif fmt == "plain":
        _read_plain(lines, t, rd)
    else:
        raise ValueError(f"{p.name}: not a Claude Code, Codex or plain JSONL transcript")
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
    want = str(Path(cwd).expanduser().resolve())
    found = []
    for f in (home / "sessions").rglob("rollout-*.jsonl"):
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for _, line in zip(range(5), fh, strict=False):
                    d = json.loads(line)
                    p = d.get("payload", d) if isinstance(d.get("payload"), dict) else d
                    c = p.get("cwd")
                    if c:
                        if c == want or c.startswith(want.rstrip(os.sep) + os.sep):
                            found.append(f)
                        break
        except (OSError, ValueError):
            continue
    return sorted(found, key=lambda p: p.stat().st_mtime)
