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
    secrets = {"MSA_MEMORY_KEY": "hermes-test-key"}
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
    spec = importlib.util.spec_from_file_location("hermes_msa_plugin", PLUGIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod._secrets = secrets
    return mod


def make(mod, tmp_path, **kw):
    p = mod.MsaMemoryProvider()
    p.initialize("sess-1", hermes_home=str(tmp_path / "hh"), platform="cli", **kw)
    return p


def test_register_returns_new_instances(provider_mod):
    got = []
    ctx = types.SimpleNamespace(register_memory_provider=got.append)
    provider_mod.register(ctx)
    provider_mod.register(ctx)
    assert got[0] is not got[1] and got[0].name == "0gm-msa-memory"


def test_availability(provider_mod):
    p = provider_mod.MsaMemoryProvider()
    assert p.is_available()
    provider_mod._secrets.clear()
    assert not p.is_available() and "MSA_MEMORY_KEY" in p.unavailable_reason()


def test_state_is_under_hermes_home(provider_mod, tmp_path):
    p = make(provider_mod, tmp_path)
    assert str(p._memory.s.wallet_dir).startswith(str(tmp_path / "hh" / "0gm-msa-memory"))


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
    assert names == ["msa_ask_memory", "msa_memory_status"]
    out = json.loads(p.handle_tool_call("msa_ask_memory", {"query": "what port?"}))
    assert '[2026-10-02] User: "x"' in out["result"]
    assert "Buffered" in json.loads(p.handle_tool_call("msa_memory_status", {}))["result"]
    assert "error" in json.loads(p.handle_tool_call("msa_ask_memory", {"query": ""}))
    assert "error" in json.loads(p.handle_tool_call("nope", {}))


def test_recall_only_turn_saves_the_question_not_the_answer(provider_mod, tmp_path):
    p = make(provider_mod, tmp_path)
    history = [
        {"role": "user", "content": "when does the cron run?"},
        {"role": "assistant", "tool_calls": [{"function": {"name": "msa_ask_memory", "arguments": "{}"}}]},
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
            "tool_calls": [{"function": {"name": "msa_ask_memory"}}, {"function": {"name": "terminal"}}],
        },
        {"role": "assistant", "content": "Moved to 05:00."},
    ]
    p.sync_turn("move it to 05:00", "Moved to 05:00.", messages=history2)
    p.on_session_end([])
    assert "Moved to 05:00." in json.dumps(p._memory.store.read()["buffer"])


def test_unavailable_reason_when_package_missing(provider_mod, monkeypatch):
    real = provider_mod.importlib.util.find_spec
    monkeypatch.setattr(
        provider_mod.importlib.util, "find_spec", lambda name: None if name == "msa_memory" else real(name)
    )
    p = provider_mod.MsaMemoryProvider()
    reason = p.unavailable_reason()
    assert not p.is_available()
    assert "not importable" in reason and "python_dependencies" in reason and "reinstall" not in reason
