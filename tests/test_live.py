"""Live check against the real 0G router. Opt in: ZGM_MEMORY_LIVE=1 and ZGM_MEMORY_LIVE_KEY (a throwaway wallet).

Run:  ZGM_MEMORY_LIVE=1 ZGM_MEMORY_LIVE_KEY=... pytest -m live -s
It asks one question (a few cents, about $0.07 on 0GM-2.0) and saves nothing. The full before/save/after run is scripts/live_e2e.py.
"""

from __future__ import annotations

import os

import pytest

from zgm_memory.config import Settings
from zgm_memory.memory import Memory

pytestmark = pytest.mark.live

LIVE = os.environ.get("ZGM_MEMORY_LIVE") == "1" and os.environ.get("ZGM_MEMORY_LIVE_KEY")


@pytest.mark.skipif(not LIVE, reason="set ZGM_MEMORY_LIVE=1 and ZGM_MEMORY_LIVE_KEY to run")
def test_live_ask(tmp_path):
    s = Settings.from_env(key=os.environ["ZGM_MEMORY_LIVE_KEY"])
    s.home = tmp_path
    res = Memory(s).ask("Which port did we move the Brindlemoor ingest worker to?")
    assert res.reply is not None and res.reply.text
    assert res.reply.usd < 0.10
