"""The Hermes provider, with Hermes's two imported modules stubbed so the test runs without Hermes installed."""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import types
from pathlib import Path

import pytest

from .conftest import FakeTransport, answer

PLUGIN = Path(__file__).resolve().parents[1] / "integrations" / "hermes" / "__init__.py"


@pytest.fixture
def provider_mod(monkeypatch):
    secrets = {"ZGM_MEMORY_KEY": "hermes-test-key"}
    mp = types.ModuleType("agent.memory_provider")

    class MemoryProvider:  # the parts of the ABC the plugin uses
        pass

    mp.MemoryProvider = MemoryProvider
    mp.spawn_context_thread = lambda target, *, name, daemon=True, args=(), kwargs=None: threading.Thread(
        target=target, args=args, kwargs=kwargs, name=name, daemon=daemon
    )
    ss = types.ModuleType("agent.secret_scope")
    ss.get_secret = lambda name, default=None: secrets.get(name, default)
    monkeypatch.setitem(sys.modules, "agent", types.ModuleType("agent"))
    monkeypatch.setitem(sys.modules, "agent.memory_provider", mp)
    monkeypatch.setitem(sys.modules, "agent.secret_scope", ss)
    spec = importlib.util.spec_from_file_location("hermes_zgm_plugin", PLUGIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod._secrets = secrets
    return mod


def make(mod, tmp_path, **kw):
    p = mod.ZgmMemoryProvider()
    p.initialize("sess-1", hermes_home=str(tmp_path / "hh"), platform="cli", **kw)
    return p


def test_register_returns_new_instances(provider_mod):
    got = []
    ctx = types.SimpleNamespace(register_memory_provider=got.append)
    provider_mod.register(ctx)
    provider_mod.register(ctx)
    assert got[0] is not got[1] and got[0].name == "0gm-memory"


def test_availability(provider_mod):
    p = provider_mod.ZgmMemoryProvider()
    assert p.is_available()
    provider_mod._secrets.clear()
    assert not p.is_available() and "ZGM_MEMORY_KEY" in p.unavailable_reason()


def test_state_is_under_hermes_home(provider_mod, tmp_path):
    p = make(provider_mod, tmp_path)
    assert str(p._memory.s.wallet_dir).startswith(str(tmp_path / "hh" / "0gm-memory"))


def test_sync_turn_buffers_redacted_text(provider_mod, tmp_path):
    p = make(provider_mod, tmp_path)
    secret = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    p.sync_turn(f"use token {secret}", "done")
    p.on_session_end([])
    buf = p._memory.store.read()["buffer"]
    assert [m["role"] for m in buf] == ["user", "assistant"]
    assert secret not in json.dumps(buf)


def test_subagents_do_not_write(provider_mod, tmp_path):
    p = make(provider_mod, tmp_path, agent_context="subagent")
    p.sync_turn("hello", "hi")
    p.on_session_end([])
    assert p._memory.store.read()["buffer"] == []


def test_tools(provider_mod, tmp_path, make_client):
    p = make(provider_mod, tmp_path)
    tr = FakeTransport([(200, answer('[2026-10-02] User: "x"'))])
    p._memory.client = make_client(tr)
    names = [s["name"] for s in p.get_tool_schemas()]
    assert names == ["zgm_ask_memory", "zgm_memory_status"]
    out = json.loads(p.handle_tool_call("zgm_ask_memory", {"query": "what port?"}))
    assert '[2026-10-02] User: "x"' in out["result"]
    assert "Buffered" in json.loads(p.handle_tool_call("zgm_memory_status", {}))["result"]
    assert "error" in json.loads(p.handle_tool_call("zgm_ask_memory", {"query": ""}))
    assert "error" in json.loads(p.handle_tool_call("nope", {}))


def test_recall_only_turn_saves_the_question_not_the_answer(provider_mod, tmp_path):
    p = make(provider_mod, tmp_path)
    history = [
        {"role": "user", "content": "when does the cron run?"},
        {"role": "assistant", "tool_calls": [{"function": {"name": "zgm_ask_memory", "arguments": "{}"}}]},
        {"role": "tool", "content": '[2026-11-20] User: "04:10"'},
        {"role": "assistant", "content": "At 04:10 (local buffer)."},
    ]
    p.sync_turn("when does the cron run?", "At 04:10 (local buffer).", messages=history)
    p.on_session_end([])
    buf = p._memory.store.read()["buffer"]
    assert [m["role"] for m in buf] == ["user"]
    # a turn that also used another tool keeps its answer
    history2 = history + [
        {"role": "user", "content": "move it to 05:00"},
        {
            "role": "assistant",
            "tool_calls": [{"function": {"name": "zgm_ask_memory"}}, {"function": {"name": "terminal"}}],
        },
        {"role": "assistant", "content": "Moved to 05:00."},
    ]
    p.sync_turn("move it to 05:00", "Moved to 05:00.", messages=history2)
    p.on_session_end([])
    assert "Moved to 05:00." in json.dumps(p._memory.store.read()["buffer"])


def _save(p, user, reply, **identity):
    history = [{"role": "user", "content": user, **identity}, {"role": "assistant", "content": reply}]
    p.sync_turn(user, reply, messages=history)
    p.on_session_end([])
    return p._memory.store.read()["buffer"]


def test_new_turn_after_resume_and_replay(provider_mod, tmp_path):
    first = make(provider_mod, tmp_path)
    before = _save(first, "first", "answer one", message_uid="a" * 32)
    resumed = make(provider_mod, tmp_path, resumed=True, message_count=2)
    after = _save(resumed, "next", "answer two", message_uid="b" * 32)
    assert len(after) == 4 and after[:2] == before
    assert after[2]["content"].endswith("next") and after[3]["content"].endswith("answer two")
    assert _save(resumed, "next", "answer two", message_uid="b" * 32) == after


def test_replay_is_not_a_second_turn_with_identical_words(provider_mod, tmp_path):
    p = make(provider_mod, tmp_path)
    first = _save(p, "same", "reply", message_uid="a" * 32)
    assert _save(p, "same", "reply", message_uid="a" * 32) == first
    assert len(_save(p, "same", "reply", message_uid="b" * 32)) == 4


def test_stable_identity_across_process_and_session_boundaries(provider_mod, tmp_path):
    p = make(provider_mod, tmp_path)
    before = _save(p, "again", "confirmed", message_uid="a" * 32)
    p.shutdown()
    p = make(provider_mod, tmp_path, resumed=True, message_count=17)
    assert _save(p, "again", "confirmed", message_uid="a" * 32) == before
    p.on_session_switch("other", reset=True)
    assert len(_save(p, "again", "confirmed", message_uid="a" * 32)) == 4
    p.on_session_switch("sess-1", reset=True)
    p.on_session_switch("sess-1", rewound=True)
    assert len(_save(p, "again", "confirmed", message_uid="a" * 32)) == 4
    assert len(_save(p, "again", "confirmed", message_uid="c" * 32)) == 6
    separate = make(provider_mod, tmp_path / "other-profile")
    assert _save(separate, "again", "confirmed", message_uid="a" * 32) == before


def test_platform_fallback_matches_reloaded_id_without_exposing_it(provider_mod, tmp_path):
    p = make(provider_mod, tmp_path)
    event = "inbound-example"
    original = _save(p, "text", "ok", platform_message_id=event)
    assert _save(p, "text", "ok", message_id=event) == original
    assert len(_save(p, "text", "ok", message_id="other-event")) == 4
    assert event not in json.dumps(p._memory.store.read()["seen"])


@pytest.mark.parametrize(
    "row",
    [
        None,
        {"message_uid": ""},
        {"message_uid": "[redacted]"},
        {"platform_message_id": "one", "message_id": "two"},
        {"content": "automatic continuation", "message_uid": "b" * 32},
        {"observed": True, "message_uid": "a" * 32},
        {"display_kind": "system", "message_uid": "a" * 32},
        {"_absorbed_message_uids": ["b" * 32], "message_uid": "a" * 32},
    ],
)
def test_unidentified_turns_never_inherit_an_earlier_id(provider_mod, tmp_path, caplog, row):
    p = make(provider_mod, tmp_path)
    _save(p, "same", "ok", message_uid="a" * 32)
    history = None
    if row is not None:
        history = [
            {"role": "user", "content": "same", "message_uid": "a" * 32},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "same", **row},
        ]
    for _ in range(2):
        p.sync_turn("same", "ok", messages=history)
    p.shutdown()
    assert len(p._memory.store.read()["buffer"]) == 6
    assert caplog.text.count("without deduplication") == 1


def test_recall_and_tool_rows_do_not_choose_the_turn_id(provider_mod, tmp_path):
    p = make(provider_mod, tmp_path)
    for uid, tool in (("a", "zgm_ask_memory"), ("b", "terminal")):
        history = [
            {"role": "user", "content": "question", "message_uid": uid * 32},
            {"role": "assistant", "tool_calls": [{"function": {"name": tool}}]},
            {"role": "tool", "content": "data", "message_uid": "c" * 32},
            {"role": "assistant", "content": "reply"},
        ]
        for _ in range(2):
            p.sync_turn("question", "reply", messages=history)
    p.shutdown()
    state = p._memory.store.read()
    assert len(state["seen"]["hermes:sess-1"]) == 3
    assert state["buffer"][0]["content"].count("question") == 2
    assert state["buffer"][1]["content"].endswith("reply")


@pytest.mark.parametrize("same", [True, False])
def test_overlapping_writers(provider_mod, tmp_path, monkeypatch, same):
    writers = [make(provider_mod, tmp_path) for _ in range(2)]
    ready = threading.Barrier(2, timeout=5)

    def synchronised(add):
        def save(*args, **kwargs):
            ready.wait()
            return add(*args, **kwargs)

        return save

    for i, p in enumerate(writers):
        monkeypatch.setattr(p._memory, "add_records", synchronised(p._memory.add_records))
        uid = "a" if same or not i else "b"
        p.sync_turn("text", "reply", messages=[{"role": "user", "content": "text", "message_uid": uid * 32}])
    for p in writers:
        p.shutdown()
        assert not p._thread.is_alive()
    state = writers[0]._memory.store.read()
    assert len(state["buffer"]) == len(state["seen"]["hermes:sess-1"]) == (2 if same else 4)


def test_failed_state_write_does_not_mark_the_turn_seen(provider_mod, tmp_path, monkeypatch):
    p = make(provider_mod, tmp_path)
    original = _save(p, "first", "ok", message_uid="a" * 32)

    def fail(_state):
        raise OSError("simulated write failure")

    with monkeypatch.context() as m:
        m.setattr(p._memory.store, "_write", fail)
        assert _save(p, "second", "ok", message_uid="b" * 32) == original
    saved = _save(p, "second", "ok", message_uid="b" * 32)
    assert len(saved) == 4 and saved[:2] == original
    assert _save(p, "second", "ok", message_uid="b" * 32) == saved


def test_reused_platform_id_for_different_questions(provider_mod, tmp_path):
    p = make(provider_mod, tmp_path)
    _save(p, "first", "answer one", message_id="1")
    second = _save(p, "another", "answer two", message_id="1")
    assert len(second) == 4 and second[-1]["content"].endswith("answer two")
    assert _save(p, "another", "answer two", message_id="1") == second


def test_new_reply_to_the_same_user_row(provider_mod, tmp_path):
    p = make(provider_mod, tmp_path)
    user = {"role": "user", "content": "question", "message_uid": "a" * 32}
    for reply, uid in [("first response", "b"), ("second response", "c"), ("second response", "c")]:
        history = [user, {"role": "assistant", "content": reply, "message_uid": uid * 32}]
        p.sync_turn("question", reply, messages=history)
    p.shutdown()
    state = p._memory.store.read()
    assert len(state["seen"]["hermes:sess-1"]) == 3
    assert state["buffer"][0]["content"].count("question") == 1
    assert state["buffer"][1]["content"].count("second response") == 1


def test_existing_counter_records_survive_upgrade(provider_mod, tmp_path):
    from zgm_memory.transcripts import Record

    p = make(provider_mod, tmp_path, resumed=True, message_count=2)
    legacy = [
        Record("sess-1:1:u", "user", "older question", "2026-01-01"),
        Record("sess-1:1:a", "assistant", "older answer", "2026-01-01"),
    ]
    p._memory.add_records("hermes:sess-1", legacy)
    before = p._memory.store.read()
    after = _save(p, "new question", "new answer", message_uid="d" * 32)
    assert len(after) == 4 and after[:2] == before["buffer"]
    previous = set(before["seen"]["hermes:sess-1"])
    assert len(previous) == 2 and previous < set(p._memory.store.read()["seen"]["hermes:sess-1"])


def test_platform_fallback_uses_project_redaction(provider_mod, tmp_path):
    p = make(provider_mod, tmp_path)
    p._memory.rules.literals = ["violet", "amber"]
    saved = _save(p, "colour violet", "done", platform_message_id="event")
    assert "violet" not in str(saved)
    # The same platform event with the same visible input has the same ID.
    assert _save(p, "colour amber", "done", message_id="event") == saved
    assert len(_save(p, "colour amber", "done", message_id="different")) == 4


def test_platform_redaction_failure_stays_in_background_and_can_retry(provider_mod, tmp_path, monkeypatch):
    p = make(provider_mod, tmp_path)
    calls = []

    def fail():
        calls.append(threading.current_thread())
        raise RuntimeError("synthetic redaction failure")

    with monkeypatch.context() as m:
        m.setattr(p._memory, "_redactor", fail)
        assert _save(p, "question", "reply", platform_message_id="event") == []
    assert calls == [p._thread]
    assert p._memory.store.read()["seen"] == {}
    assert len(_save(p, "question", "reply", platform_message_id="event")) == 2


def test_unavailable_reason_when_package_missing(provider_mod, monkeypatch):
    real = provider_mod.importlib.util.find_spec
    monkeypatch.setattr(
        provider_mod.importlib.util, "find_spec", lambda name: None if name == "zgm_memory" else real(name)
    )
    p = provider_mod.ZgmMemoryProvider()
    reason = p.unavailable_reason()
    assert not p.is_available()
    assert "not importable" in reason and "python_dependencies" in reason and "reinstall" not in reason
