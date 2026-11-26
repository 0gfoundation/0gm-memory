"""A local index from saved text to its session date, used to check the dates 0GM-2.0 puts on quotes.

0GM-2.0 sometimes dates a quoted message with the day it was saved rather than the session it came from (FINDINGS,
18 Nov). The plugin knows the true date of everything it saved, so it keeps one-way hashes of sampled 6-word
shingles of each message with that date. When an answer quotes a line, the line's shingles are looked up, and if
the dates agree on a different day than 0GM-2.0 gave, the date is corrected and marked. Only hashes are stored, never
the text.
"""

from __future__ import annotations

import contextlib
import hashlib
import re
import sqlite3
from collections import Counter
from pathlib import Path

N = 6  # words per shingle
SAMPLE = 4  # in long messages, keep shingles whose hash is 0 mod SAMPLE, so about a quarter of them
SAMPLE_ABOVE_WORDS = (
    300  # shorter messages keep every shingle: quoted decisions are often one or two sentences
)
MIN_HITS = 2

_WORD = re.compile(r"[a-z0-9_]+")
QUOTE_LINE = re.compile(
    r"^(?P<pre>\s*[-*]?\s*\[)(?P<date>\d{4}-\d{2}-\d{2})(?P<mid>\]\s*(?:User|Assistant|user|assistant)\s*:\s*)"
    r"(?P<quote>.*)$"
)


def _hashes(text: str, *, sample: bool | None = None) -> list[int]:
    """Shingle hashes. `sample=None` samples only long texts (how messages are indexed); lookups pass False."""
    words = _WORD.findall(text.lower())
    if sample is None:
        sample = len(words) > SAMPLE_ABOVE_WORDS
    out = []
    for i in range(len(words) - N + 1):
        h = int.from_bytes(
            hashlib.blake2b(" ".join(words[i : i + N]).encode(), digest_size=8).digest(), "big"
        )
        h &= (1 << 63) - 1
        if not sample or h % SAMPLE == 0:
            out.append(h)
    return out


class DateIndex:
    def __init__(self, path: Path):
        self.path = Path(path)

    @contextlib.contextmanager
    def _db(self):
        con = sqlite3.connect(self.path, timeout=30)
        try:
            con.execute(
                "CREATE TABLE IF NOT EXISTS s (h INTEGER NOT NULL, d TEXT NOT NULL, PRIMARY KEY (h, d)) WITHOUT ROWID"
            )
            yield con
            con.commit()
        finally:
            con.close()

    def add(self, items: list[tuple[str, str]]) -> None:
        """Index (text, YYYY-MM-DD) pairs. Items without a date are skipped."""
        rows = [(h, d) for text, d in items if d for h in _hashes(text)]
        if not rows:
            return
        with self._db() as con:
            con.executemany("INSERT OR IGNORE INTO s (h, d) VALUES (?, ?)", rows)

    def date_of(self, quote: str) -> tuple[str | None, int]:
        """The date most of the quote's indexed shingles point to, and how many shingles agreed."""
        hs = []
        for part in re.split(r"\[\.\.\.\]|\.\.\.|…", quote):
            hs.extend(_hashes(part, sample=False))  # matches sampled and unsampled entries alike
        if not hs or not self.path.exists():
            return None, 0
        votes: Counter[str] = Counter()
        with self._db() as con:
            for i in range(0, len(hs), 500):
                chunk = hs[i : i + 500]
                q = "SELECT h, d FROM s WHERE h IN (%s)" % ",".join("?" * len(chunk))  # noqa: UP031
                for _, d in con.execute(q, chunk):
                    votes[d] += 1
        if not votes:
            return None, 0
        (date, n), *rest = votes.most_common()
        if rest and rest[0][1] == n:  # a tie: the same words were saved on two dates
            return None, n
        return date, n

    def correct(self, answer: str) -> tuple[str, int]:
        """Fix quote dates in an answer. Returns the new text and how many lines were changed."""
        fixed, changed = [], 0
        for line in answer.splitlines():
            m = QUOTE_LINE.match(line)
            if m:
                true_date, hits = self.date_of(m.group("quote"))
                if true_date and hits >= MIN_HITS and true_date != m.group("date"):
                    line = (
                        f"{m.group('pre')}{true_date}{m.group('mid')}{m.group('quote')}"
                        f"  (date corrected by local index; 0GM-2.0 said {m.group('date')})"
                    )
                    changed += 1
            fixed.append(line)
        return "\n".join(fixed), changed
