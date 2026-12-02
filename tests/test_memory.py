"""Buffering, flushing and the guarantee that no planted secret reaches a request body or the disk."""

from __future__ import annotations

import json
import random
import string

import pytest

from zgm_memory.client import RouterError
from zgm_memory.config import parse_ignore
from zgm_memory.memory import DATE_MARK, Memory, MemoryError_
from zgm_memory.transcripts import Record

from .conftest import FIXTURES, FakeTransport, answer, compacted, not_compacted


def rand(n, alphabet=string.ascii_letters + string.digits, seed=[0]):  # noqa: B006
    seed[0] += 1
    r = random.Random(seed[0])
    return "".join(r.choice(alphabet) for _ in range(n))


def records(n, date="2026-10-02", size=400, prefix="r"):
    out = []
    for i in range(n):
        role = "user" if i % 2 == 0 else "assistant"
        out.append(Record(f"{prefix}{i}", role, f"message {i} " + "lorem ipsum " * (size // 12), date))
    return out


def mem(settings, transport, make_client, **kw):
    return Memory(settings, client=make_client(transport), **kw)


# ---------- buffering ----------


def test_small_session_is_only_buffered(settings, make_client):
    tr = FakeTransport()
    m = mem(settings, tr, make_client)
    out = m.add_records("s1", records(4))
    assert "NOT yet in wallet memory" in out
    assert tr.requests == []
    assert m.status()["buffered_messages"] == 4


def test_resaving_adds_nothing(settings, make_client):
    m = mem(settings, FakeTransport(), make_client)
    m.add_records("s1", records(4))
    out = m.add_records("s1", records(4))
    assert "0 new records (4 already buffered or saved)" in out
    assert m.status()["buffered_messages"] == 4


def test_buffer_alternates_and_dates_every_segment(settings, make_client):
    m = mem(settings, FakeTransport(), make_client)
    m.add_records("s1", [Record("1", "user", "a", "2026-10-02"), Record("2", "assistant", "b", "2026-10-02")])
    m.add_records("s2", [Record("1", "assistant", "c", "2026-10-09"), Record("2", "user", "d", "2026-10-09")])
    buf = m.store.read()["buffer"]
    assert [x["role"] for x in buf] == ["user", "assistant", "user"]
    assert buf[0]["content"] == DATE_MARK.format("2026-10-02") + "a"
    # Assistant turns carry the date too, and a joined segment from another day gets its own marker.
    assert buf[1]["content"] == "[Session date: 2026-10-02] b\n\n[Session date: 2026-10-09] c"


def test_flush_sends_window_and_drops_archived(settings, make_client):
    tr = FakeTransport([(200, compacted(archived=9))])
    m = mem(settings, tr, make_client)
    out = m.add_records("s1", records(12, size=800))
    assert "Saved 9 of" in out
    body = tr.requests[0]
    assert body["model"] == "0gm-msa-1.1-35b"
    assert body["messages"][-1] == {"role": "user", "content": "Reply with: OK"}
    assert body["messages"][-2]["role"] == "assistant"  # window ends on an assistant turn
    assert body["messages"][0]["role"] == "user"
    st = m.status()
    assert st["memories_used"] == 1 and st["saved_messages"] == 9
    assert st["buffered_messages"] == 12 - 9
    assert st["spent_usd"] == pytest.approx(0.0011)


def test_not_compacted_keeps_buffer_and_learns_ratio(settings, make_client):
    tr = FakeTransport([(200, not_compacted(server_tokens=1000))])
    m = mem(settings, tr, make_client)
    out = m.add_records("s1", records(12, size=800))
    assert "did NOT save" in out
    st = m.status()
    assert st["buffered_messages"] == 12 and st["memories_used"] == 0
    assert st["flush_at_est_tokens"] > settings.flush_tokens


def test_quota_429_is_not_retried_and_buffer_kept(settings, make_client):
    quota = (
        429,
        {
            "error": {
                "code": "msa_access_error",
                "message": "Automatic session quota reached; reset an unused session",
            }
        },
    )
    tr = FakeTransport([quota, quota, quota])
    m = mem(settings, tr, make_client)
    out = m.add_records("s1", records(12, size=800))
    assert len(tr.requests) == 1
    assert "quota of 64 memories" in out
    assert m.status()["buffered_messages"] == 12


def test_transient_429_is_retried(settings, make_client):
    busy = (429, {"error": {"code": "msa_access_error", "message": "busy"}})
    tr = FakeTransport([busy, (503, {}), (200, compacted(5))])
    m = mem(settings, tr, make_client)
    assert "Saved 5" in m.add_records("s1", records(12, size=800))
    assert len(tr.requests) == 3


def test_save_timeout_is_not_retried(settings, make_client):
    tr = FakeTransport([TimeoutError("read timed out"), (200, compacted(5))])
    m = mem(settings, tr, make_client)
    out = m.add_records("s1", records(12, size=800))
    assert len(tr.requests) == 1
    assert "may still have saved it" in out


def test_assistant_first_buffer_gets_a_lead_turn(settings, make_client):
    tr = FakeTransport([(200, compacted(6))])
    m = mem(settings, tr, make_client)
    recs = records(13, size=800)[1:]  # starts with an assistant record
    m.add_records("s1", recs)
    assert tr.requests[0]["messages"][0]["content"] == "(continued from an earlier session)"
    assert m.status()["saved_messages"] == 5


# ---------- the leak test ----------


def planted():
    return {
        "openai": "sk-" + "proj-" + rand(40),
        "github": "gh" + "p_" + rand(36),
        "aws": "AK" + "IA" + rand(16, string.ascii_uppercase + string.digits),
        "jwt": "ey" + "J" + rand(20) + ".ey" + "J" + rand(30) + "." + rand(43),
        "pem_line": rand(64),
        "db_password": "pw" + rand(14, string.ascii_lowercase),
        "url_password": rand(12),
        "random": rand(44),
        "evm": "0x" + rand(64, "0123456789abcdef"),
        "env_file_value": "envfile" + rand(10, string.ascii_lowercase),
        "custom": "Project Nightjar",
    }


def leaky_transcript(tmp_path, s):
    pem = "-----BEGIN " + "RSA PRIVATE KEY-----\n" + s["pem_line"] + "\n-----END " + "RSA PRIVATE KEY-----"
    rows = []

    def add(kind, content, i):
        rows.append({"type": kind, "uuid": f"{kind}{i}", "sessionId": "s", "cwd": str(tmp_path),
                     "timestamp": "2026-10-02T09:00:00Z", "message": {"role": kind, "content": content}})  # fmt: skip

    add("user", f"My key is {s['openai']} and gh token {s['github']}, use it. Also {s['custom']}.", 0)
    add("assistant", [{"type": "text", "text": f"Noted. AWS id {s['aws']} and jwt {s['jwt']}."}], 0)
    add("user", f"Here is the deploy key:\n{pem}\nDB_PASSWORD={s['db_password']}", 1)
    add("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash",
                       "input": {"command": f"psql postgres://admin:{s['url_password']}@db/app"}}], 1)  # fmt: skip
    add(
        "user",
        [{"type": "tool_result", "tool_use_id": "t1", "content": f"session {s['random']} wallet {s['evm']}"}],
        2,
    )
    add(
        "assistant",
        [{"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": str(tmp_path / ".env")}}],
        2,
    )
    add(
        "user",
        [
            {
                "type": "tool_result",
                "tool_use_id": "t2",
                "content": f"NOTHING_SENSITIVE_NAME={s['env_file_value']}",
            }
        ],
        3,
    )
    for i in range(4, 40):  # enough filler to force a flush
        add("assistant", [{"type": "text", "text": "Working on the router. " * 30}], i)
        add("user", "Keep going, check the tile cache next. " * 20, i)
    add("assistant", [{"type": "text", "text": "Done."}], 99)
    p = tmp_path / "leaky.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows))
    return p


def test_no_planted_secret_reaches_the_request_or_disk(settings, make_client, tmp_path):
    s = planted()
    (tmp_path / ".0gmmemoryignore").write_text("Project Nightjar\n")
    path = leaky_transcript(tmp_path, s)
    sent: list[dict] = []
    tr = FakeTransport([(200, compacted(archived=40)), (200, compacted(archived=40))])
    client = make_client(tr)
    client.on_send = sent.append
    m = Memory(settings, client=client)
    out = m.save_transcript(path)
    assert "Saved" in out and tr.requests, out
    m.ask(f"what did I say about {s['openai']}?")  # the query is redacted too

    wire = tr.raw + json.dumps(sent)
    disk = "".join(p.read_text(errors="replace") for p in settings.wallet_dir.rglob("*") if p.is_file())
    for name, secret in s.items():
        assert secret not in wire, f"{name} reached the request body"
        assert secret not in disk, f"{name} was written to local state"
    assert "[REDACTED:" in wire
    assert "Working on the router." in wire  # ordinary text still goes
    # The key itself only ever travels in the Authorization header.
    assert settings.key not in wire
    assert all(h["Authorization"] == "Bearer " + settings.key for h in tr.headers)


def test_second_pass_catches_secrets_already_in_the_buffer(settings, make_client):
    tr = FakeTransport([(200, compacted(5))])
    m = mem(settings, tr, make_client)
    leaked = "gh" + "p_" + rand(36)
    with m.store.locked() as st:  # e.g. a buffer written by an older version without redaction
        st["buffer"] = [
            {"role": "user", "content": f"token {leaked} " + "x " * 2000, "date": ""},
            {"role": "assistant", "content": "ok " * 2000, "date": ""},
        ]
    m.flush()
    assert leaked not in tr.raw


# ---------- opt-outs ----------


def test_project_opt_out(settings, make_client, tmp_path):
    (tmp_path / ".0gmmemoryignore").write_text("# no memory for this repo\n*\n")
    tr = FakeTransport()
    src = (
        (FIXTURES / "claude_session.jsonl")
        .read_text()
        .replace("/home/dev/brindlemoor", json.dumps(str(tmp_path))[1:-1])
    )
    p = tmp_path / "s.jsonl"
    p.write_text(src)
    out = mem(settings, tr, make_client).save_transcript(p)
    assert out.startswith("Skipped: this project opts out")
    assert tr.requests == []


def test_global_disable(settings, make_client, monkeypatch):
    monkeypatch.setenv("ZGM_MEMORY_DISABLE", "1")
    tr = FakeTransport()
    m = mem(settings, tr, make_client)
    assert m.save_transcript(FIXTURES / "plain.jsonl").startswith("Skipped")
    with pytest.raises(MemoryError_):
        m.ask("anything")
    assert tr.requests == []


def test_explicit_rules_are_used(settings, make_client):
    rules = parse_ignore("tile_lru_cache\n")
    m = mem(settings, FakeTransport(), make_client, rules=rules)
    m.save_transcript(FIXTURES / "plain.jsonl", rules=rules)
    assert "tile_lru_cache" not in json.dumps(m.store.read()["buffer"])


# ---------- ask ----------


def test_ask_formats_reply_and_local_hits(settings, make_client):
    tr = FakeTransport([(200, answer('[2026-10-02] User: "port 7431"'))])
    m = mem(settings, tr, make_client)
    m.add_records(
        "s",
        [
            Record("1", "user", "we chose the kestrel sidecar", "2026-11-20"),
            Record("2", "assistant", "ok", "2026-11-20"),
        ],
    )
    res = m.ask("what about the kestrel sidecar?")
    text = res.render()
    assert '[2026-10-02] User: "port 7431"' in text
    assert "memory tool memory_search, 2 memory documents read" in text
    assert "Also in the local buffer" in text and "kestrel sidecar" in text
    assert tr.requests[0]["max_tokens"] == 6000


def test_local_hits_ignore_how_to_search_words(settings, make_client):
    """Agents write queries like 'Find dated verbatim messages explaining why ...'; the filler must not count."""
    m = mem(settings, FakeTransport(), make_client)
    m.add_records(
        "s",
        [
            Record(
                "1",
                "user",
                "store audit timestamps in UTC: the DST switch double counted an hour",
                "2026-11-24",
            ),
            Record("2", "assistant", "done", "2026-11-24"),
        ],
    )
    q = "Find dated verbatim project messages explaining why audit timestamps are stored in UTC with a Z suffix."
    hits = m._local_hits(q)
    assert hits and "DST switch" in hits[0]


def test_local_hits_return_the_whole_message_up_to_1000_chars(settings, make_client):
    m = mem(settings, FakeTransport(), make_client)
    msg = (
        "Change the audit timestamps to UTC with a trailing Z. Reason: the Hamburg warehouse switched off daylight "
        "saving on 25 October and the nightly report double counted an hour. Decision: convert to local time only "
        "in the dispatcher UI, never in pallet-ledger."
    )
    long_msg = "filler words here. " * 200 + "the kestrel sidecar decision " + "more filler text. " * 200
    m.add_records(
        "s",
        [
            Record("1", "user", msg, "2026-11-24"),
            Record("2", "assistant", "ok", "2026-11-24"),
            Record("3", "user", long_msg, "2026-11-24"),
        ],
    )
    hits = m._local_hits("audit timestamps UTC Hamburg")
    assert hits[0].endswith("never in pallet-ledger.")  # whole message, not cut mid-sentence
    (k,) = m._local_hits("kestrel sidecar decision")
    body = k.split(": ", 1)[1]
    assert "kestrel sidecar decision" in body and body.startswith("[...]") and body.endswith("[...]")
    assert len(body) <= 1000 + 12


def test_ask_empty_query(settings, make_client):
    with pytest.raises(MemoryError_):
        mem(settings, FakeTransport(), make_client).ask("   ")


def test_ask_auth_error_is_clear(settings, make_client):
    tr = FakeTransport([(401, {"error": {"message": "invalid api key"}})])
    with pytest.raises(RouterError) as e:
        mem(settings, tr, make_client).ask("q")
    assert "refused" in str(e.value) and len(tr.requests) == 1


def test_status_says_it_covers_one_state_folder(settings, make_client):
    m = mem(settings, FakeTransport(), make_client)
    assert "this state folder only" in m.status_text()
    assert m.status()["scope"].startswith("this state folder only")


# ---------- dates across several sessions ----------

SESSIONS = {
    "2026-09-03": (
        "We moved the dev server to port 47831 because the Zebra scanner bridge on the dock PCs hard codes 8080.",
        "Done: the default port is now 47831 and the env var is PALLET_LEDGER_PORT.",
    ),
    "2026-10-15": (
        "Pin tabulate to 0.9.0, because 0.10.0 changed the github table padding and broke the finance golden file.",
        "Pinned tabulate==0.9.0 with a comment explaining the golden file diff.",
    ),
    "2026-11-20": (
        "Revert the occupancy cache, the serve process showed bay C7 occupied for twenty minutes after release.",
        "Reverted; report and serve read SQLite directly again.",
    ),
}


def test_wrong_quote_dates_are_corrected_across_sessions(settings, make_client):
    """0GM-2.0 sometimes dates a quote with the save day. Three sessions on three dates, saved later; the answer misdates
    two quotes. The local index fixes both and marks them, leaves the right one alone and ignores unknown text."""
    reply = "\n".join(
        [
            f'[2026-11-24] User: "{SESSIONS["2026-09-03"][0]}"',  # wrong: the save day
            f'- [2026-11-20] Assistant: "{SESSIONS["2026-10-15"][1]}"',  # wrong: another session's day
            f'[2026-11-20] User: "{SESSIONS["2026-11-20"][0]}"',  # right
            '[2026-11-24] User: "something this machine never saved, so it cannot be checked at all"',
        ]
    )
    tr = FakeTransport([(200, answer(reply))])
    m = mem(settings, tr, make_client)
    for day, (u, a) in SESSIONS.items():
        m.add_records(
            f"s-{day}", [Record("u", "user", u, day), Record("a", "assistant", a, day)], flush=False
        )
    res = m.ask("port, tabulate pin and the cache revert")
    lines = res.text.splitlines()
    assert res.corrected_dates == 2
    assert lines[0].startswith("[2026-09-03] User:") and "0GM-2.0 said 2026-11-24" in lines[0]
    assert lines[1].startswith("- [2026-10-15] Assistant:") and "0GM-2.0 said 2026-11-20" in lines[1]
    assert lines[2] == f'[2026-11-20] User: "{SESSIONS["2026-11-20"][0]}"'
    assert lines[3].startswith("[2026-11-24]") and "corrected" not in lines[3]
    assert "2 quote dates corrected" in res.render()


def test_shortened_quote_is_still_dated(settings, make_client):
    long = SESSIONS["2026-09-03"][0] + " " + "Filler sentence about forklifts and pallets. " * 30
    quoted = SESSIONS["2026-09-03"][0][:60] + " [...] " + "Filler sentence about forklifts and pallets."
    tr = FakeTransport([(200, answer(f'[2026-11-24] User: "{quoted}"'))])
    m = mem(settings, tr, make_client)
    m.add_records(
        "s",
        [Record("u", "user", long, "2026-09-03"), Record("a", "assistant", "ok", "2026-09-03")],
        flush=False,
    )
    assert m.ask("port").text.startswith("[2026-09-03] User:")


# ---------- concurrency: the state lock is never held across a network call ----------


class SlowTransport:
    """Blocks the save call until released; answers asks at once."""

    def __init__(self, archived):
        import threading

        self.started, self.release = threading.Event(), threading.Event()
        self.archived = archived

    def __call__(self, req, timeout):
        body = json.loads(req.data)
        if body["max_tokens"] == 400:  # a save
            self.started.set()
            assert self.release.wait(10)
            return 200, json.dumps(compacted(self.archived)).encode()
        return 200, json.dumps(answer("NO RELEVANT MESSAGES.")).encode()


def _flush_in_thread(m, n=12):
    import threading

    out = {}
    t = threading.Thread(target=lambda: out.setdefault("r", m.add_records("s1", records(n, size=800))))
    t.start()
    return t, out


def test_ask_and_status_are_not_blocked_by_a_running_save(settings, make_client):
    slow = SlowTransport(5)
    saver = mem(settings, slow, make_client)
    t, out = _flush_in_thread(saver)
    assert slow.started.wait(10)
    other = mem(settings, slow, make_client)  # a second process on the same wallet
    assert "NO RELEVANT MESSAGES" in other.ask("anything").text  # would hang if the state lock were held
    assert other.status()["buffered_messages"] == 12
    second = other.add_records("s2", records(2, prefix="x"))  # buffering still works; it does not send twice
    assert "Another process is saving" in second
    slow.release.set()
    t.join(10)
    assert "Saved 5 of" in out["r"]
    st = other.status()
    assert st["memories_used"] == 1 and st["buffered_messages"] == 12 - 5 + 2


def test_record_appended_to_the_message_in_flight_is_kept(settings, make_client):
    slow = SlowTransport(
        10
    )  # 10 records just pass the 2,000-token window, and the server archives all of them
    saver = mem(settings, slow, make_client)
    t, out = _flush_in_thread(saver, n=10)
    assert slow.started.wait(10)
    other = mem(settings, slow, make_client)
    # the buffer ends on an assistant message; another assistant record for it is merged into that message
    other.add_records("s3", [Record("late", "assistant", "LATE ASSISTANT TEXT", "2026-10-02")], flush=False)
    slow.release.set()
    t.join(10)
    buf = other.store.read()["buffer"]
    assert "Saved 10 of 10" in out["r"]
    assert [m["content"] for m in buf] == ["LATE ASSISTANT TEXT"]


def test_ask_timeout_is_not_retried(settings, make_client):
    tr = FakeTransport([TimeoutError("read timed out"), (200, answer("late"))])
    with pytest.raises(RouterError) as e:
        mem(settings, tr, make_client).ask("q")
    assert "timed out" in str(e.value) and len(tr.requests) == 1


def test_log_timestamps_are_always_iso(settings, make_client):
    m = mem(settings, FakeTransport([(200, compacted(5))]), make_client)
    m.add_records("s1", records(12, size=800))
    events = [json.loads(line) for line in m.store.log_path.read_text().splitlines()]
    assert {e["event"] for e in events} >= {"save", "flush"}
    assert all(isinstance(e["ts"], str) and e["ts"][:2] == "20" for e in events)


def test_opencode_export_is_redacted_before_buffering(settings, make_client, tmp_path):
    key = "sk-" + "proj-" + rand(40)
    doc = json.loads((FIXTURES / "opencode_session.json").read_text())
    doc["messages"][0]["text"] = f"use the vendor key {key} for the scanner bridge"
    p = tmp_path / "ses.json"
    p.write_text(json.dumps(doc))
    tr = FakeTransport()
    m = mem(settings, tr, make_client)
    out = m.save_transcript(p)
    assert "(opencode)" in out and "openai-key" in out
    assert key not in json.dumps(m.store.read()["buffer"]) and key not in tr.raw
