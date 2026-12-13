"""0GM-CMSA memory provider for Hermes Agent.

Each completed turn is buffered locally (secrets redacted first). Once the buffer passes about 70K tokens it is sent to
the 0G router as one plain multi-turn call, which the server archives into the wallet's in-model memory. Recall is a
tool, not automatic prefetch: a lookup takes seconds to over a minute, too slow to run before every turn.

All work runs in this provider's instance, bound to the profile's HERMES_HOME in initialize(). The key comes from
Hermes's secret scope (ZGM_MEMORY_KEY), never from os.environ or files.
"""

from __future__ import annotations

import datetime
import hashlib
import importlib.util
import json
import logging
import threading
import uuid
from pathlib import Path
from typing import Any

from agent.memory_provider import MemoryProvider, spawn_context_thread
from agent.secret_scope import get_secret

logger = logging.getLogger(__name__)

NAME = "0gm-memory"
KEY_ENV = "ZGM_MEMORY_KEY"
LEGACY_KEY_ENV = "MSA_MEMORY_KEY"  # the name before the rename to 0gm-memory, still read
LEGACY_NAME = "0gm-msa-memory"

ASK_SCHEMA = {
    "name": "zgm_ask_memory",
    "description": (
        "Search long-term memory (0GM-CMSA memory holding past conversations) for messages relevant to a question. "
        "Returns VERBATIM quotes of past messages with their dates, or NO RELEVANT MESSAGES; it does not answer, so "
        "reason over the quotes yourself. Slow (seconds to over a minute) and costs a few cents per call (about "
        "$0.07 on 0GM-2.0): ask one specific, self-contained question."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to look for, with any names you know."}
        },
        "required": ["query"],
    },
}
STATUS_SCHEMA = {
    "name": "zgm_memory_status",
    "description": "What is buffered locally and what has been saved to 0GM-CMSA memory. Free, no network call.",
    "parameters": {"type": "object", "properties": {}},
}


def _recall_only(messages) -> bool:
    """True when the last turn's only tool calls were this provider's own (zgm_ask_memory, zgm_memory_status).
    `messages` is Hermes's OpenAI-style history; the turn is everything after the last user message."""
    if not messages:
        return False
    from zgm_memory.transcripts import is_own_tool

    own = other = 0
    for m in reversed(messages):
        if not isinstance(m, dict):
            continue
        if m.get("role") == "user":
            break
        for call in m.get("tool_calls") or []:
            fn = (call or {}).get("function") or {}
            if is_own_tool(fn.get("name") or call.get("name"), fn.get("arguments")):
                own += 1
            else:
                other += 1
    return bool(own) and not other


def _message_identity(
    messages, user_content: str, assistant_content: str
) -> tuple[str, str, str | None] | None:
    """Snapshot only the current IDs before Hermes can change the history."""
    user = next(
        (m for m in reversed(messages or []) if isinstance(m, dict) and m.get("role") == "user"), None
    )
    if (
        not user
        or user.get("content") != user_content
        or user.get("_absorbed_message_uids")
        or user.get("observed")
        or user.get("display_kind")
    ):
        return None
    uid = user.get("message_uid")
    if uid is None:
        # Live gateway rows use platform_message_id, restored rows use message_id.
        live, stored = user.get("platform_message_id"), user.get("message_id")
        if live is not None and stored is not None and live != stored:
            return None
        event = live if live is not None else stored
        if not _usable_id(event):
            return None
        kind, uid = "platform", event
    elif _usable_id(uid):
        kind = "hermes"
    else:
        return None
    reply = messages[-1]
    # Regenerating a response may leave the user row intact but create a new assistant row.
    if (
        isinstance(reply, dict)
        and reply.get("role") == "assistant"
        and reply.get("content") == assistant_content
        and _usable_id(reply.get("message_uid"))
    ):
        return kind, uid, reply["message_uid"]
    return kind, uid, None


def _message_ids(identity: tuple[str, str, str | None] | None, user_content: str, memory) -> tuple[str, str]:
    if identity is None:
        # A replay is indistinguishable from a legitimate repeated prompt.
        turn = uuid.uuid4().hex
        return turn, turn
    kind, uid, reply_uid = identity
    # Some transports reuse their numbers. Bind them to the redacted input as well.
    parts = [kind, uid]
    if kind == "platform":
        parts.append(memory._redactor().redact(user_content))
    # The source scopes IDs to the session. Never put raw platform IDs in the seen list.
    turn = hashlib.sha256(json.dumps(parts).encode()).hexdigest()
    return turn, hashlib.sha256(f"{turn}:{reply_uid}".encode()).hexdigest() if reply_uid else turn


def _usable_id(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and "redacted" not in value.lower()


def _key() -> str:
    return (get_secret(KEY_ENV) or get_secret(LEGACY_KEY_ENV) or "").strip()


def _tool_error(msg: str) -> str:
    return json.dumps({"error": str(msg)[:2000]}, ensure_ascii=False)


class ZgmMemoryProvider(MemoryProvider):
    def __init__(self) -> None:
        self._memory = None
        self._session_id = ""
        self._warned_unidentified = False
        self._writes = False
        self._thread: threading.Thread | None = None

    @property
    def name(self) -> str:
        return NAME

    # ---------- lifecycle ----------

    def is_available(self) -> bool:
        return bool(_key()) and importlib.util.find_spec("zgm_memory") is not None

    def unavailable_reason(self) -> str:
        if importlib.util.find_spec("zgm_memory") is None:
            return (
                "The 0gm-memory Python package is not importable from Hermes's environment. It is this plugin's "
                "declared dependency (python_dependencies in plugin.yaml, from PyPI); see the plugin README for how "
                "to install it."
            )
        return f"Set {KEY_ENV} (hermes memory setup) to an API key from https://pc.0g.ai."

    def initialize(self, session_id: str, **kwargs) -> None:
        from zgm_memory.config import ProjectRules, Settings, load_project_rules, migrate_dir
        from zgm_memory.memory import Memory

        key = _key()
        settings = Settings.from_env(key=key)
        settings.key_source = "hermes secret"
        settings.home = migrate_dir(
            Path(kwargs["hermes_home"]) / LEGACY_NAME, Path(kwargs["hermes_home"]) / NAME
        )
        cwd = kwargs.get("cwd")
        rules = load_project_rules(cwd) if cwd else ProjectRules()
        self._memory = Memory(settings, rules=rules)
        self._session_id = session_id or ""
        # Only the primary agent writes; subagents, cron runs and flushes would duplicate or pollute memory.
        self._writes = kwargs.get("agent_context", "primary") == "primary" and not rules.opted_out

    def on_session_switch(self, new_session_id: str, **kwargs) -> None:
        self._session_id = new_session_id or self._session_id

    def system_prompt_block(self) -> str:
        return (
            "Long-term memory: call zgm_ask_memory when the user refers to earlier conversations or decisions you do "
            "not have in context. It returns dated verbatim quotes, not answers."
        )

    # ---------- tools ----------

    def get_tool_schemas(self) -> list[dict[str, Any]]:
        return [ASK_SCHEMA, STATUS_SCHEMA]

    def handle_tool_call(self, tool_name: str, args: dict[str, Any], **kwargs) -> str:
        if self._memory is None:
            return _tool_error("0gm-memory is not initialized")
        try:
            if tool_name == "zgm_ask_memory":
                return json.dumps(
                    {"result": self._memory.ask(str(args.get("query", ""))).render()}, ensure_ascii=False
                )
            if tool_name == "zgm_memory_status":
                return json.dumps({"result": self._memory.status_text()}, ensure_ascii=False)
        except Exception as e:  # noqa: BLE001 - errors go back to the model
            return _tool_error(f"{type(e).__name__}: {e}")
        return _tool_error(f"unknown tool {tool_name}")

    # ---------- saving ----------

    def sync_turn(
        self, user_content: str, assistant_content: str, *, session_id: str = "", messages=None
    ) -> None:
        if not self._writes or self._memory is None or not (user_content or assistant_content):
            return
        from zgm_memory.transcripts import Record

        sid = session_id or self._session_id or "session"
        identity = _message_identity(messages, user_content, assistant_content)
        if identity is None and not self._warned_unidentified:
            logger.warning(
                "0gm-memory: no reliable user message ID. Preserving unidentified turns without deduplication."
            )
            self._warned_unidentified = True
        today = datetime.date.today().isoformat()
        if _recall_only(messages):
            # The answer restates memory quotes; saving it would echo old answers back in later lookups.
            assistant_content = ""
        memory = self._memory

        def _save() -> None:
            try:
                user_id, reply_id = _message_ids(identity, user_content, memory)
                records = [
                    Record(f"v2:{user_id}:u", "user", user_content or "", today),
                    Record(f"v2:{reply_id}:a", "assistant", assistant_content or "", today),
                ]
                records = [r for r in records if r.text.strip()]
                logger.debug("0gm-memory: %s", memory.add_records(f"hermes:{sid}", records))
            except Exception as e:  # noqa: BLE001 - never break the agent's turn
                logger.warning("0gm-memory save failed: %s", e)

        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)
        self._thread = spawn_context_thread(_save, name="zgm-memory-sync")
        self._thread.start()

    def on_session_end(self, messages: list[dict[str, Any]]) -> None:
        # Turns are already buffered by sync_turn; the buffer is sent when it is big enough, which may be in a
        # later session. Just let a running save finish.
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=10.0)

    def shutdown(self) -> None:
        self.on_session_end([])

    # ---------- setup ----------

    def get_config_schema(self) -> list[dict[str, Any]]:
        return [
            {
                "key": "api_key",
                "description": "0G API key for a wallet used only for this profile's memory",
                "secret": True,
                "required": True,
                "env_var": KEY_ENV,
                "url": "https://pc.0g.ai",
            }
        ]

    def save_config(self, values: dict[str, Any], hermes_home: str) -> None:
        """Env-var only: the key is the one setting, and Hermes stores it in .env."""


def register(ctx) -> None:
    ctx.register_memory_provider(ZgmMemoryProvider())
