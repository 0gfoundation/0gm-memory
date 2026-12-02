#!/usr/bin/env python3
"""Live end-to-end check against the real 0G router, driven over MCP stdio as an agent drives it.

  before  ask each planted question in a fresh server process (expect NO RELEVANT MESSAGES)
  save    one server process: save_session on three invented sessions, then memory_status
  after   a fresh server process per question: ask_memory (expect the planted fact, quoted)
  all     before, save, after

The sessions are invented (a project called Quillfern) and generated deterministically; three facts are planted
once each, and two fake secrets are planted to check they never leave the machine. Needs ZGM_MEMORY_KEY for a test
wallet. State goes to a fresh ZGM_MEMORY_HOME under --out, so local buffers from other runs are not mixed in.

Usage: ZGM_MEMORY_KEY=... python scripts/live_e2e.py all --out e2e-results
Spend is read from the server's billing field and printed; a run costs well under $0.50.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
import uuid
from pathlib import Path

FACTS = [
    {
        "id": "queue",
        "session": 1,
        "user": "The thumbnail jobs keep piling up in the default queue on the render box. Can you split them out?",
        "assistant": (
            "Done: thumbnail jobs now go to their own queue, `quillfern-thumbs-lowprio`, with a concurrency of 3. "
            "I set it in `render/queues.py` (`THUMB_QUEUE = 'quillfern-thumbs-lowprio'`) so full renders are no "
            "longer stuck behind them."
        ),
        "question": "Which queue did we move the Quillfern thumbnail jobs to, and what concurrency did it get?",
        "answer": ["quillfern-thumbs-lowprio"],
    },
    {
        "id": "flag",
        "session": 2,
        "user": "How do I turn on the experimental tile stitcher without editing the config?",
        "assistant": (
            "Start the worker with `--stitch-mode=lattice9`. Any other value, or no flag, keeps the old stitcher, so "
            "production is unaffected."
        ),
        "question": "What command-line flag turns on the experimental tile stitcher in Quillfern?",
        "answer": ["lattice9"],
    },
    {
        "id": "bug",
        "session": 3,
        "user": "The nightly export sometimes writes the same frame twice. Any idea why?",
        "assistant": (
            "The bug is in `flush_frame_ring()` in `export/ring.py`: it advanced the read index after the write, so a "
            "retry re-sent the last frame. I now advance the index before writing and made the writer idempotent on "
            "frame number."
        ),
        "question": "Which function caused the Quillfern nightly export to write the same frame twice?",
        "answer": ["flush_frame_ring"],
    },
]

MODULES = ["render/worker.py", "render/queues.py", "tiles/stitch.py", "tiles/cache.py", "export/ring.py",
           "export/writer.py", "api/routes.py", "api/auth.py", "deploy/render.yaml", "tests/test_stitch.py"]  # fmt: skip
NOUNS = ["frame", "tile", "layer", "pass", "atlas", "sprite", "batch", "mesh", "palette", "shard"]
PROSE = [
    "The public interface is unchanged, so callers do not need to move.",
    "Unit and integration tests pass against the local Redis on 6379.",
    "One behaviour change: empty batches are now skipped instead of logged as errors.",
    "I left a TODO where the retry budget is still hard-coded.",
    "Building the atlas index on each request was the slow part; it is now cached at start-up.",
    "Most of the diff moves code; the logic change is about a dozen lines.",
]


def _code(rng, name):
    n = rng.choice(NOUNS)
    lines = [f"def {name}({n}s, *, limit=100):", f'    """Return up to `limit` {n}s that pass checks."""', "    out = []",
             f"    for {n} in {n}s:"]  # fmt: skip
    for _ in range(rng.randint(4, 9)):
        f = rng.choice(["width", "height", "origin", "status", "owner_id", "layer", "zone"])
        lines += [
            f"        if not {n}.{f}:",
            f"            log.debug('skip %s: no {f}', {n}.id)",
            "            continue",
        ]
    return "\n".join(
        lines
        + [f"        out.append({n})", "        if len(out) >= limit:", "            break", "    return out"]
    )


def make_sessions(out: Path, secrets: list[str]) -> list[Path]:
    rng = random.Random(20261124)
    paths = []
    for n, date, k in [(1, "2026-10-05", 40), (2, "2026-10-12", 40), (3, "2026-10-19", 44)]:
        recs, parent, t = [], None, 0

        def add(kind, content, date=date, recs=recs, n=n):
            nonlocal parent, t
            t += 1
            u = str(uuid.UUID(int=rng.getrandbits(128)))
            recs.append({"type": kind, "uuid": u, "parentUuid": parent, "isSidechain": False,
                         "sessionId": f"quillfern-{n}", "cwd": "/home/dev/quillfern",
                         "timestamp": f"{date}T{9 + t // 60:02d}:{t % 60:02d}:00.000Z",
                         "message": {"role": kind, "content": content}})  # fmt: skip
            parent = u

        facts = [f for f in FACTS if f["session"] == n]
        slots = sorted(rng.sample(range(2, k // 2), len(facts)))  # first half: the newest turns stay buffered
        add("user", f"Morning. Quillfern session {n}: let's keep going on the render service.")
        add("assistant", [{"type": "text", "text": "Sure, starting from where we left off."}])
        if n == 1:  # planted secrets: must be redacted before anything is buffered or sent
            add("user", f"Use this key for the staging bucket: {secrets[0]} and DEPLOY_PASSWORD={secrets[1]}")
            add("assistant", [{"type": "text", "text": "Noted, I will not write them to the repo."}])
        for i in range(k):
            if slots and i == slots[0]:
                slots.pop(0)
                f = facts.pop(0)
                add("user", f["user"])
                add("assistant", [{"type": "text", "text": f["assistant"]}])
                continue
            mod = rng.choice(MODULES)
            fn = f"{rng.choice(['load', 'select', 'merge', 'build', 'check'])}_{rng.choice(NOUNS)}s"
            add("user", f"Can you tidy up `{mod}`? Start with `{fn}`.")
            for name, inp, result in [
                ("Read", {"file_path": mod}, _code(rng, fn)),
                (
                    "Bash",
                    {"command": "python -m pytest -q"},
                    f"{rng.randint(40, 140)} passed in {rng.uniform(1, 9):.2f}s",
                ),
            ]:
                tid = "toolu_" + uuid.UUID(int=rng.getrandbits(128)).hex[:20]
                add("assistant", [{"type": "tool_use", "id": tid, "name": name, "input": inp}])
                add("user", [{"type": "tool_result", "tool_use_id": tid, "content": result}])
            text = " ".join(rng.sample(PROSE, 3))
            add(
                "assistant",
                [
                    {
                        "type": "text",
                        "text": f"Done with `{fn}` in `{mod}`. {text}\n\n```python\n{_code(rng, fn)}\n```",
                    }
                ],
            )
        add("user", "Thanks, that is all for today.")
        add("assistant", [{"type": "text", "text": "Good session. Everything is committed."}])
        p = out / f"session{n}.jsonl"
        p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
        paths.append(p)
    return paths


def mcp(env: dict, calls: list[tuple[str, dict]]) -> list[dict]:
    p = subprocess.Popen([sys.executable, "-m", "zgm_memory", "serve"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True, env=env)  # fmt: skip

    def rpc(i, method, params=None):
        p.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n"
        )
        p.stdin.flush()
        return json.loads(p.stdout.readline())

    rpc(
        0,
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "0"}},
    )
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
    out = []
    for i, (name, args) in enumerate(calls, 1):
        t = time.time()
        r = rpc(i, "tools/call", {"name": name, "arguments": args})["result"]
        out.append({"tool": name, "args": args, "is_error": r["isError"], "text": r["content"][0]["text"],
                    "secs": round(time.time() - t, 1)})  # fmt: skip
    p.stdin.close()
    p.wait(timeout=60)
    return out


def spent(home: Path) -> float:
    total = 0.0
    for log in home.rglob("log.jsonl"):
        for line in log.read_text().splitlines():
            d = json.loads(line)
            total += float(d.get("usd") or 0) if d.get("event") in ("ask", "flush", "flush_not_saved") else 0
    return total


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["before", "save", "after", "all"])
    ap.add_argument("--out", default="e2e-results")
    a = ap.parse_args()
    if not os.environ.get("ZGM_MEMORY_KEY"):
        sys.exit("Set ZGM_MEMORY_KEY to a test wallet's key.")
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    home = out / "state"
    env = dict(os.environ, ZGM_MEMORY_HOME=str(home))
    # Fake secrets, made fresh per run and never printed.
    rng = random.SystemRandom()
    alnum = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    secrets = [
        "sk-" + "".join(rng.choice(alnum) for _ in range(40)),
        "pw" + "".join(rng.choice(alnum) for _ in range(16)),
    ]
    results = out / "results.jsonl"
    steps = ["before", "save", "after"] if a.step == "all" else [a.step]
    summary = {}
    for step in steps:
        rows = []
        if step == "save":
            paths = make_sessions(out, secrets)
            rows = mcp(
                env, [("save_session", {"transcript_path": str(p)}) for p in paths] + [("memory_status", {})]
            )
            state = (home / "wallets").rglob("state.json")
            on_disk = "".join(p.read_text() for p in state)
            summary["secrets_on_disk"] = sum(s in on_disk for s in secrets)
            summary["saved"] = any("Saved" in r["text"] for r in rows)
        else:
            found = 0
            for f in FACTS:
                (r,) = mcp(env, [("ask_memory", {"query": f["question"]})])
                low = r["text"].lower()
                r.update(fact=f["id"], found=all(x.lower() in low for x in f["answer"]),
                         secret_in_answer=any(s in r["text"] for s in secrets))  # fmt: skip
                found += r["found"]
                rows.append(r)
            summary[step] = f"{found}/{len(FACTS)}"
        with open(results, "a") as fh:
            for r in rows:
                fh.write(json.dumps({"step": step, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **r}) + "\n")
        for r in rows:
            print(
                f"--- {step} {r['tool']} ({r['secs']}s){' found' if r.get('found') else ''}\n{r['text']}\n",
                flush=True,
            )
    summary["spent_usd"] = round(spent(home), 6)
    print("SUMMARY " + json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
