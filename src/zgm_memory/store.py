"""Local state for one wallet: the buffer, what has been seen and saved, and an event log. All under one lock."""

from __future__ import annotations

import contextlib
import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

if os.name == "nt":
    import msvcrt

    def _lock(fh) -> None:
        fh.seek(0)
        while True:
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
                return
            except OSError:  # LK_LOCK gives up after ~10 s; keep waiting
                time.sleep(0.5)

    def _unlock(fh) -> None:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)

    def _try_lock(fh) -> bool:
        fh.seek(0)
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

else:
    import fcntl

    def _lock(fh) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)

    def _unlock(fh) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    def _try_lock(fh) -> bool:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False


MAX_SOURCES = 2000  # transcripts remembered in `seen`; the oldest are forgotten first
MAX_FLUSH_RECORDS = 500


def _private_dir(d: Path) -> None:
    d.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        with contextlib.suppress(OSError):
            os.chmod(d, 0o700)


def empty_state() -> dict[str, Any]:
    return {
        "version": 1,
        "buffer": [],  # messages not yet archived: {"role", "content", "date"}
        "seen": {},  # source (transcript path or session key) -> record ids already buffered
        "seen_order": [],  # sources, oldest first, for pruning
        "flushes": [],  # one record per flush attempt
        "ratio": 1.0,  # server tokens / estimated tokens, learnt when a flush falls short of the threshold
        "spent_usd": 0.0,
    }


class Store:
    def __init__(self, wallet_dir: Path):
        self.dir = Path(wallet_dir)
        _private_dir(self.dir)
        self.state_path = self.dir / "state.json"
        self.lock_path = self.dir / "lock"  # state.json; held briefly, never across a network call
        self.log_path = self.dir / "log.jsonl"

    @contextlib.contextmanager
    def locked(self) -> Iterator[dict[str, Any]]:
        """The state, under an exclusive lock, written back atomically on a clean exit."""
        with open(self.lock_path, "a+") as lk:
            _lock(lk)
            try:
                st = self._read()
                yield st
                self._write(st)
            finally:
                _unlock(lk)

    @contextlib.contextmanager
    def flush_lock(self) -> Iterator[bool]:
        """Held for the whole of a save to the wallet, separate from the state lock. Yields False, without
        waiting, when another process holds it."""
        with open(self.dir / "flush.lock", "a+") as lk:
            got = _try_lock(lk)
            try:
                yield got
            finally:
                if got:
                    _unlock(lk)

    def read(self) -> dict[str, Any]:
        """A snapshot without taking the lock, for status display."""
        return self._read()

    def _read(self) -> dict[str, Any]:
        st = empty_state()
        if self.state_path.exists():
            try:
                st.update(json.loads(self.state_path.read_text(encoding="utf-8")))
            except ValueError:
                broken = self.state_path.with_suffix(f".broken-{int(time.time())}.json")
                self.state_path.replace(broken)
                self.log({"event": "state_unreadable", "moved_to": broken.name})
        return st

    def _write(self, st: dict[str, Any]) -> None:
        order = st["seen_order"]
        while len(order) > MAX_SOURCES:
            st["seen"].pop(order.pop(0), None)
        st["flushes"] = st["flushes"][-MAX_FLUSH_RECORDS:]
        tmp = self.state_path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(st, ensure_ascii=False, indent=1))
            f.flush()
            os.fsync(
                f.fileno()
            )  # so a crash or power cut leaves the old state or the new one, never an empty file
        if os.name != "nt":
            with contextlib.suppress(OSError):
                os.chmod(tmp, 0o600)
        os.replace(tmp, self.state_path)

    def log(self, event: dict[str, Any]) -> None:
        # The log's own ISO timestamp always wins; a flush record's float "ts" is kept as "at".
        extra = {("at" if k == "ts" else k): v for k, v in event.items()}
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **extra}
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
