"""Saving to and asking a wallet's memory. Used by the CLI, the MCP server and the Hermes provider.

How saving works: 0GM-2.0 writes memory when the server compacts a conversation, which it does by itself once a plain
multi-turn chat completions call passes 65,536 tokens (`msa.auto_compact.status: "compacted"`). A shorter call, or one
long message, saves nothing. So transcripts are buffered locally and sent as one multi-turn call once the buffer passes
about 70K estimated tokens.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from zgm_memory.client import Reply, RouterClient, RouterError
from zgm_memory.config import (
    MEMORY_QUOTA,
    SERVER_THRESHOLD,
    ProjectRules,
    Settings,
    disabled_globally,
    load_project_rules,
)
from zgm_memory.dateindex import DateIndex
from zgm_memory.redact import Redactor
from zgm_memory.store import Store
from zgm_memory.transcripts import Record, opencode_transcript, read_transcript

ASK_PROMPT = (
    "Search your stored memory of my past conversations for the messages relevant to this:\n{query}\n\n"
    "Return ONLY verbatim quotes of the relevant past messages (mine and yours), one per line, in chronological "
    "order, in this form:\n"
    '[YYYY-MM-DD] User: "exact text"\n'
    '[YYYY-MM-DD] Assistant: "exact text"\n'
    "Each stored message starts with a [Session date: YYYY-MM-DD] marker. Date each quote with the marker of the "
    "message it comes from, never with today's date or the date the memory was saved. "
    "Do not answer the question. Do not summarize or paraphrase. Quote every relevant message you find; you may "
    "shorten a long message with [...] but keep the relevant sentences word for word. "
    "If nothing relevant is stored, reply exactly: NO RELEVANT MESSAGES."
)
CLOSE = [{"role": "user", "content": "Reply with: OK"}]
LEAD = {"role": "user", "content": "(continued from an earlier session)"}
DATE_MARK = "[Session date: {}] "
DATE_RE = re.compile(r"\[Session date: \d{4}-\d{2}-\d{2}\] ")
_STOPWORDS = set(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "but",
        "of",
        "to",
        "in",
        "on",
        "for",
        "with",
        "what",
        "which",
        "when",
        "where",
        "who",
        "how",
        "did",
        "do",
        "does",
        "we",
        "our",
        "you",
        "your",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "it",
        "this",
        "that",
        "these",
        "those",
        "there",
        "their",
        "from",
        "about",
        "into",
        "have",
        "has",
        "had",
        "not",
        "any",
        "all",
        "can",
        "could",
        "would",
        "should",
        "will",
        "just",
        "than",
        "then",
        "them",
        "they",
        "me",
        "my",
        "i",
    ]
)

# Words agents put in memory queries that say how to search, not what for ("find dated verbatim messages ...").
_QUERY_FILLER = {
    "find", "dated", "verbatim", "quote", "quotes", "quoted", "message", "messages", "project", "projects",
    "explain", "explains", "explaining", "explained", "past", "earlier", "previous", "relevant", "specific",
    "discussed", "discussion", "mention", "mentioned", "mentions", "session", "sessions", "memory", "said",
    "looking", "search", "show", "tell", "give", "need", "want",
}  # fmt: skip


SNIPPET_CHARS = 1000


def _snippet(content: str, low: str, hit: list[str]) -> str:
    """The whole message if it fits in SNIPPET_CHARS, else a window that size centred on the matched words."""
    flat = " ".join(content.split())
    if len(flat) <= SNIPPET_CHARS:
        return flat
    lowflat = " ".join(low.split())
    spots = sorted(p for p in (lowflat.find(w) for w in hit) if p >= 0) or [0]
    mid = (spots[0] + spots[-1]) // 2 if spots[-1] - spots[0] < SNIPPET_CHARS else spots[0]
    start = max(0, min(mid - SNIPPET_CHARS // 2, len(flat) - SNIPPET_CHARS))
    out = flat[start : start + SNIPPET_CHARS]
    return ("[...] " if start else "") + out + (" [...]" if start + SNIPPET_CHARS < len(flat) else "")


class MemoryError_(Exception):
    """A user-facing failure (bad input, disabled). The message is safe to show."""


def est_tokens(msg: dict[str, Any]) -> int:
    """Rough token count: characters / 4, plus a little per message. Code runs lower on the server; see `ratio`."""
    return len(msg["content"]) // 4 + 4


@dataclass
class AskResult:
    text: str
    reply: Reply | None
    corrected_dates: int
    local_hits: list[str]

    def render(self) -> str:
        out = [self.text]
        if self.local_hits:
            out.append("\nAlso in the local buffer (recent sessions not yet saved to wallet memory):")
            out.extend(f"- {h}" for h in self.local_hits)
        if self.reply is not None:
            r = self.reply
            out.append(
                f"\n[0GM-CMSA: memory tool {r.tool_called or 'not called'}, {r.read_documents} memory documents read, "
                f"{r.secs:.0f}s, ${r.usd:.4f}"
                + (f", {self.corrected_dates} quote dates corrected" if self.corrected_dates else "")
                + "]"
            )
        return "\n".join(out)


class Memory:
    def __init__(
        self, settings: Settings, *, client: RouterClient | None = None, rules: ProjectRules | None = None
    ):
        self.s = settings
        self.rules = rules or ProjectRules()
        self.client = client or RouterClient(
            settings.key, settings.base_url, max_retries=settings.max_retries
        )
        self.store = Store(settings.wallet_dir)
        self.index = DateIndex(settings.wallet_dir / "dates.sqlite")
        self.flush_failed = False  # set when a save to the wallet fails; the CLI exits non-zero

    # ---------- redaction ----------

    def _redactor(self, rules: ProjectRules | None = None) -> Redactor:
        r = rules or self.rules
        return Redactor(literals=r.literals, patterns=r.patterns, entropy=self.s.redact_entropy)

    # ---------- ask ----------

    def ask(self, query: str) -> AskResult:
        if disabled_globally():
            raise MemoryError_("0gm-memory is disabled (ZGM_MEMORY_DISABLE=1).")
        query = (query or "").strip()
        if not query:
            raise MemoryError_("The query is empty.")
        red = self._redactor()
        clean_query = red.redact(query)
        reply = self.client.chat(
            self.s.model,
            [{"role": "user", "content": ASK_PROMPT.format(query=clean_query)}],
            max_tokens=6000,
            timeout=self.s.ask_timeout,
            # A lookup that timed out once would most likely time out again: retrying turned a 300 s limit into up
            # to 25 minutes inside an agent's tool call. Rate limits and gateway errors are still retried.
            retry_on_timeout=False,
        )
        text, corrected = self.index.correct(reply.text or "(empty reply from 0GM-2.0)")
        hits = self._local_hits(clean_query)
        self.store.log(
            {
                "event": "ask",
                "secs": round(reply.secs, 1),
                "usd": reply.usd,
                "tool_called": reply.tool_called,
                "read_docs": reply.read_documents,
                "chars": len(reply.text),
                "prompt_tokens": reply.usage.get("prompt_tokens"),
                "completion_tokens": reply.usage.get("completion_tokens"),
                "dates_corrected": corrected,
                "request_id": reply.request_id,
            }
        )
        with self.store.locked() as st:
            st["spent_usd"] = round(st.get("spent_usd", 0.0) + reply.usd, 6)
        return AskResult(text, reply, corrected, hits)

    def _local_hits(self, query: str, limit: int = 5) -> list[str]:
        """Buffered messages sharing most of the query's rarer words: they are not in wallet memory yet."""
        words = {
            w for w in re.findall(r"[A-Za-z0-9_]{4,}", query.lower()) if w not in _STOPWORDS | _QUERY_FILLER
        }
        words |= {
            w.lower() for w in re.findall(r"\b[A-Z0-9]{3}\b", query) if not w.isdigit()
        }  # UTC, WAL, CSV
        if not words:
            return []
        need = max(1, min(len(words), max(2, (len(words) + 1) // 2)))
        st = self.store.read()
        scored = []
        for m in st["buffer"]:
            content = DATE_RE.sub("", m["content"])
            low = content.lower()
            hit = [w for w in words if re.search(r"(?<![a-z0-9])" + re.escape(w), low)]
            if len(hit) >= need:
                snippet = _snippet(content, low, hit)
                scored.append((len(hit), f"[{m.get('date') or 'undated'}] {m['role'].title()}: {snippet}"))
        scored.sort(key=lambda x: -x[0])
        return [s for _, s in scored[:limit]]

    # ---------- save ----------

    def _path_rule(self, rules: ProjectRules | None):
        return (rules or self.rules).path_ignored

    def save_transcript(
        self, path: str | Path, rules: ProjectRules | None = None, *, flush: bool = True
    ) -> str:
        if disabled_globally():
            return "Skipped: 0gm-memory is disabled (ZGM_MEMORY_DISABLE=1). Nothing was read or sent."
        p = Path(path).expanduser()
        if not p.is_file():
            raise MemoryError_(f"No such file: {p}")
        return self._save_parsed(
            lambda ignored: read_transcript(
                p, tool_result_chars=self.s.tool_result_chars, path_ignored=ignored
            ),
            rules,
            flush,
            p.name,
        )

    def save_opencode(self, doc: dict, rules: ProjectRules | None = None, *, flush: bool = True) -> str:
        """Save an OpenCode session given in the shape of `opencode session export` (see zgm_memory.opencode)."""
        if disabled_globally():
            return "Skipped: 0gm-memory is disabled (ZGM_MEMORY_DISABLE=1). Nothing was read or sent."
        sid = str((doc.get("info") or {}).get("id") or "session")
        return self._save_parsed(
            lambda ignored: opencode_transcript(
                doc, tool_result_chars=self.s.tool_result_chars, path_ignored=ignored
            ),
            rules,
            flush,
            sid,
        )

    def _save_parsed(self, parse, rules: ProjectRules | None, flush: bool, name: str) -> str:
        t = parse(self._path_rule(rules))
        if rules is None:
            # The transcript's own working directory decides which .0gmmemoryignore applies.
            rules = load_project_rules(t.cwd) if t.cwd else self.rules
            if rules.path_globs:  # re-read so the project's path: rules drop tool output too
                t = parse(rules.path_ignored)
        if rules.opted_out:
            return f"Skipped: this project opts out of memory ({rules.root}/.0gmmemoryignore contains '*')."
        return self.add_records(t.path, t.records, rules=rules, flush=flush, label=f"{name} ({t.format})")

    def add_records(
        self,
        source: str,
        records: Iterable[Record],
        *,
        rules: ProjectRules | None = None,
        flush: bool = True,
        label: str | None = None,
    ) -> str:
        """Buffer new records from one source (deduplicated by record id), then flush if the buffer is big enough."""
        if disabled_globally():
            return "Skipped: 0gm-memory is disabled (ZGM_MEMORY_DISABLE=1)."
        red = self._redactor(rules)
        records = list(records)
        with self.store.locked() as st:
            seen = set(st["seen"].get(source, []))
            new = [r for r in records if r.id not in seen]
            clean = [Record(r.id, r.role, red.redact(r.text), r.date) for r in new]
            added = self._append(st["buffer"], clean)
            if source not in st["seen"]:
                st["seen_order"].append(source)
            st["seen"][source] = sorted(seen | {r.id for r in new})
            self.index.add([(r.text, r.date) for r in clean])
            lines = [
                f"{label or source}: {len(new)} new records ({len(records) - len(new)} already buffered or saved), "
                f"~{added:,} estimated tokens added."
            ]
            if red.counts:
                kinds = ", ".join(f"{k} {n}" for k, n in sorted(red.counts.items()))
                lines.append(f"Redacted before buffering: {kinds}.")
            if not flush:
                lines.append(self._buffer_line(st))
        if flush:
            lines += self._flush()
        self.store.log(
            {
                "event": "save",
                "source": source,
                "new_records": len(new),
                "added_est": added,
                "redacted": dict(red.counts),
            }
        )
        return "\n".join(lines)

    @staticmethod
    def _append(buf: list[dict[str, Any]], records: list[Record]) -> int:
        """Append records keeping the buffer strictly alternating. Every message segment starts with its session
        date, for both roles, so 0GM-2.0 can date a quote from the text it quotes."""
        added = 0
        for r in records:
            seg = (DATE_MARK.format(r.date) if r.date else "") + r.text
            if buf and buf[-1]["role"] == r.role:
                last = buf[-1]
                if r.date and r.date == last.get("date"):
                    seg = r.text  # same session day: the marker is already above
                last["content"] += "\n\n" + seg
                last["date"] = r.date or last.get("date", "")
                added += len(seg) // 4
            else:
                m = {"role": r.role, "content": seg, "date": r.date}
                buf.append(m)
                added += est_tokens(m)
        return added

    def flush(self) -> str:
        """Send the buffer now if it is big enough (`save` already does this)."""
        return "\n".join(self._flush())

    def _need(self, st: dict[str, Any]) -> int:
        return int(self.s.flush_tokens / max(0.3, st.get("ratio", 1.0)))

    def _buffer_line(self, st: dict[str, Any]) -> str:
        total = sum(est_tokens(m) for m in st["buffer"])
        return (
            f"Buffered locally, NOT yet in wallet memory: {len(st['buffer'])} messages, ~{total:,} estimated tokens. "
            f"The server only saves calls above {SERVER_THRESHOLD:,} tokens, so the buffer is sent at "
            f"~{self._need(st):,} estimated tokens."
        )

    def _flush(self) -> list[str]:
        """Send full windows of the buffer. The state lock is held only to plan a window and to apply the result,
        never during the network call (up to ZGM_MEMORY_SAVE_TIMEOUT), so asks and other saves are not held up. A
        separate flush lock keeps two processes from sending the same window; if another process is already
        saving, this one leaves the buffer to it."""
        out: list[str] = []
        with self.store.flush_lock() as got:
            if not got:
                with self.store.locked() as st:
                    return [
                        "Another process is saving this buffer to wallet memory now; new records go with the next "
                        "save. " + self._buffer_line(st)
                    ]
            while True:
                with self.store.locked() as st:
                    total = sum(est_tokens(m) for m in st["buffer"])
                    if total < self._need(st):
                        out.append(self._buffer_line(st))
                        return out
                    plan = self._plan(st)
                if isinstance(plan, str):
                    out.append(plan)
                    return out
                line, ok = self._send(plan)
                out.append(line)
                if not ok:
                    return out

    def _plan(self, st: dict[str, Any]) -> dict[str, Any] | str:
        buf, need = st["buffer"], self._need(st)
        lead = [LEAD] if buf[0]["role"] == "assistant" else []
        end, tok = 0, 0
        while end < len(buf) and tok < need:
            tok += est_tokens(buf[end])
            end += 1
        while end > 0 and buf[end - 1]["role"] != "assistant":  # a window ends on an assistant turn
            end -= 1
        if end == 0:
            return "The buffer holds one oversized user message with no reply yet; waiting for more."
        red = Redactor(entropy=self.s.redact_entropy)  # second pass on the exact body that leaves the machine
        window = lead + [{"role": m["role"], "content": red.redact(m["content"])} for m in buf[:end]]
        return {
            "lead": len(lead),
            "end": end,
            "tok": tok,
            "window": window,
            "sent": [m["content"] for m in buf[:end]],
        }

    def _send(self, plan: dict[str, Any]) -> tuple[str, bool]:
        window, end, tok, nlead = plan["window"], plan["end"], plan["tok"], plan["lead"]
        try:
            # No retry on a read timeout: the server may already have saved the window, and resending would save
            # it twice. Rate limits and gateway errors are retried, as the call never reached the model.
            r = self.client.chat(
                self.s.model,
                window + CLOSE,
                max_tokens=400,
                timeout=self.s.save_timeout,
                retry_on_timeout=False,
            )
        except RouterError as e:
            self.flush_failed = True
            with self.store.locked() as st:
                st["flushes"].append(
                    {"ts": time.time(), "ok": False, "error": str(e)[:300], "sent": len(window)}
                )
                kept = len(st["buffer"])
            self.store.log({"event": "flush_failed", "error": str(e)[:300], "status": e.status})
            hint = ""
            if e.quota:
                hint = (
                    f" The wallet has reached its quota of {MEMORY_QUOTA} memories. Use a new wallet for this project, "
                    "or raise ZGM_MEMORY_FLUSH_TOKENS so each save holds more."
                )
            elif e.maybe_processed:
                hint = " The server may still have saved it; if so, the next flush will save these messages again."
            return f"Flush FAILED, nothing removed from the buffer ({kept} messages kept): {e}.{hint}", False
        ac = r.auto_compact
        archived = int(ac.get("newly_archived_messages") or 0)
        rec = {
            "ts": time.time(),
            "sent": len(window),
            "est_tokens": tok,
            "status": ac.get("status"),
            "archived": archived,
            "active_prompt_tokens": ac.get("active_prompt_tokens"),
            "memory_id": ac.get("memory_id"),
            "usd": r.usd,
            "prompt_tokens": r.usage.get("prompt_tokens"),
            "completion_tokens": r.usage.get("completion_tokens"),
            "secs": round(r.secs, 1),
            "request_id": r.request_id,
        }
        with self.store.locked() as st:
            buf = st["buffer"]
            st["spent_usd"] = round(st.get("spent_usd", 0.0) + r.usd, 6)
            if ac.get("status") == "compacted" and archived:
                real = max(0, min(archived - nlead, end))
                # Only flushes remove messages and they hold the flush lock, so buf[:end] is still what was sent,
                # except that a save meanwhile may have appended to the last sent message: keep that remainder.
                rest = None
                if real and real <= len(buf):
                    last, sent_last = buf[real - 1]["content"], plan["sent"][real - 1]
                    if len(last) > len(sent_last) and last.startswith(sent_last):
                        rest = {**buf[real - 1], "content": last[len(sent_last) :].lstrip("\n")}
                del buf[:real]
                if rest and rest["content"]:
                    buf.insert(0, rest)
                rec.update(ok=True, archived=real)
                st["flushes"].append(rec)
                left = sum(est_tokens(m) for m in buf)
                line = (
                    f"Saved {real} of {end} messages to wallet memory (status compacted, ${r.usd:.4f}, {r.secs:.0f}s). "
                    f"{len(buf)} messages (~{left:,} est. tokens) stay buffered: the server keeps the newest turns "
                    "active and does not archive them."
                )
                ok = True
            else:
                rec["ok"] = False
                st["flushes"].append(rec)
                server = int(ac.get("active_prompt_tokens") or 0)
                if (
                    server and server < SERVER_THRESHOLD
                ):  # chars/4 overestimates code: learn the ratio, wait for more
                    st["ratio"] = max(0.3, min(1.0, server / max(tok, 1)))
                line = (
                    f"Flush did NOT save: status {ac.get('status')!r}, server counted {server:,} tokens "
                    f"(threshold {SERVER_THRESHOLD:,}). Nothing archived; buffer kept ({len(buf)} messages). "
                    f"It will be sent again at ~{self._need(st):,} estimated tokens."
                )
                ok = False
        self.store.log({"event": "flush" if ok else "flush_not_saved", **rec})
        return line, ok

    # ---------- status ----------

    def status(self) -> dict[str, Any]:
        st = self.store.read()
        fl = st["flushes"]
        ok = [f for f in fl if f.get("ok")]
        last = fl[-1] if fl else None
        return {
            "wallet": self.s.wallet,
            "key_source": self.s.key_source,
            "state_dir": str(self.s.wallet_dir),
            "buffered_messages": len(st["buffer"]),
            "buffered_est_tokens": sum(est_tokens(m) for m in st["buffer"]),
            "flush_at_est_tokens": self._need(st),
            "saved_messages": sum(f.get("archived", 0) for f in ok),
            "memories_used": len(ok),
            "memory_quota": MEMORY_QUOTA,
            "failed_flushes": len(fl) - len(ok),
            "sources_seen": len(st["seen"]),
            "spent_usd": round(st.get("spent_usd", 0.0), 6),
            "last_flush": last,
            "disabled": disabled_globally(),
            "scope": "this state folder only; other state folders on the same wallet count their own",
        }

    def status_text(self) -> str:
        s = self.status()
        lines = [
            f"Wallet {s['wallet']} (key from {s['key_source']}), state in {s['state_dir']}",
            f"Buffered, not yet in memory: {s['buffered_messages']} messages, ~{s['buffered_est_tokens']:,} est. tokens "
            f"(sent at ~{s['flush_at_est_tokens']:,}).",
            f"Saved: {s['saved_messages']} messages in {s['memories_used']} of {s['memory_quota']} memories; "
            f"{s['failed_flushes']} flushes failed.",
            f"Transcripts seen: {s['sources_seen']}. Spent from this state folder: ${s['spent_usd']:.4f}.",
            "These numbers cover this state folder only. Another agent on the same wallet with its own folder (Hermes "
            "keeps one under $HERMES_HOME; ZGM_MEMORY_HOME also changes it) counts its own saves and spend, and the "
            f"wallet's {s['memory_quota']}-memory quota is shared by all of them.",
        ]
        if s["last_flush"]:
            lf = s["last_flush"]
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(lf.get("ts", 0)))
            what = (
                f"saved {lf.get('archived')} messages"
                if lf.get("ok")
                else (lf.get("error") or lf.get("status"))
            )
            lines.append(f"Last flush {when}: {what}.")
        if s["disabled"]:
            lines.append("ZGM_MEMORY_DISABLE is set: nothing is read or sent.")
        return "\n".join(lines)
