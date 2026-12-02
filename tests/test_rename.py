"""The rename from 0gm-msa-memory to 0gm-memory: old variable names, data folder, ignore file, command and tool
names keep working."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from zgm_memory import config
from zgm_memory.config import (
    Settings,
    data_root,
    disabled_globally,
    find_ignore_file,
    migrate_dir,
    resolve_key,
)
from zgm_memory.transcripts import is_own_tool


def test_old_key_variable_is_a_fallback(monkeypatch):
    monkeypatch.setenv("MSA_MEMORY_KEY", "old-key")
    assert resolve_key() == ("old-key", "MSA_MEMORY_KEY")
    monkeypatch.setenv("ZGM_MEMORY_KEY", "new-key")
    assert resolve_key() == ("new-key", "ZGM_MEMORY_KEY")


def test_old_keychain_and_plugin_variables_are_fallbacks(monkeypatch):
    monkeypatch.setattr(config, "keychain_lookup", lambda service: f"from-{service}")
    monkeypatch.setenv("MSA_KEY_SERVICE", "item")
    assert resolve_key() == ("from-item", "keychain:item")
    monkeypatch.delenv("MSA_KEY_SERVICE")
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_MSA_MEMORY_KEY", "plugin-old")
    assert resolve_key() == ("plugin-old", "plugin settings")
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_ZGM_MEMORY_KEY", "plugin-new")
    assert resolve_key() == ("plugin-new", "plugin settings")


def test_old_setting_names_are_read_and_new_ones_win(monkeypatch, tmp_path):
    monkeypatch.setenv("MSA_MEMORY_MODEL", "old-model")
    monkeypatch.setenv("MSA_MEMORY_FLUSH_TOKENS", "80000")
    s = Settings.from_env(key="k")
    assert (s.model, s.flush_tokens) == ("old-model", 80_000)
    monkeypatch.setenv("ZGM_MEMORY_MODEL", "new-model")
    assert Settings.from_env(key="k").model == "new-model"
    monkeypatch.setenv("MSA_MEMORY_DISABLE", "1")
    assert disabled_globally()
    monkeypatch.delenv("ZGM_MEMORY_HOME")
    monkeypatch.setenv("MSA_MEMORY_HOME", str(tmp_path / "old-home"))
    assert data_root() == tmp_path / "old-home"


def _old_state(root: Path) -> Path:
    old = root / "0gm-msa-memory"
    (old / "wallets" / "abc123").mkdir(parents=True)
    (old / "wallets" / "abc123" / "buffer.jsonl").write_text('{"text": "buffered"}\n')
    (old / "hook.log").write_text("old log\n")
    return old


def test_migrate_dir_copies_once_and_keeps_the_old_folder(tmp_path):
    old = _old_state(tmp_path)
    new = tmp_path / "0gm-memory"
    assert migrate_dir(old, new) == new
    assert (new / "wallets" / "abc123" / "buffer.jsonl").read_text() == '{"text": "buffered"}\n'
    assert (old / "wallets" / "abc123" / "buffer.jsonl").exists() and (old / "hook.log").exists()
    # Later runs never copy again, so new state is not overwritten by the old folder.
    (new / "hook.log").write_text("new log\n")
    (old / "hook.log").write_text("changed old log\n")
    migrate_dir(old, new)
    assert (new / "hook.log").read_text() == "new log\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "0gm-memory",
        "0gm-msa-memory",
    ]  # no temp folder left


def test_migrate_dir_without_old_state_does_nothing(tmp_path):
    new = tmp_path / "0gm-memory"
    assert migrate_dir(tmp_path / "0gm-msa-memory", new) == new
    assert not new.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="pathlib cannot build POSIX paths on Windows")
def test_data_root_migrates_the_old_data_folder_on_first_run(monkeypatch, tmp_path):
    monkeypatch.delenv("ZGM_MEMORY_HOME")
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("os.name", "posix")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    _old_state(tmp_path)
    root = data_root()
    assert root == tmp_path / "0gm-memory"
    assert (root / "wallets" / "abc123" / "buffer.jsonl").exists()
    assert (tmp_path / "0gm-msa-memory" / "wallets" / "abc123" / "buffer.jsonl").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows data directory")
def test_data_root_migrates_on_windows(monkeypatch, tmp_path):
    monkeypatch.delenv("ZGM_MEMORY_HOME")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    _old_state(tmp_path)
    assert (data_root() / "wallets" / "abc123" / "buffer.jsonl").exists()


def test_old_ignore_file_is_still_read_and_the_new_one_wins(tmp_path):
    (tmp_path / ".msamemoryignore").write_text("*\n")
    assert find_ignore_file(tmp_path) == tmp_path / ".msamemoryignore"
    (tmp_path / ".0gmmemoryignore").write_text("secret\n")
    assert find_ignore_file(tmp_path) == tmp_path / ".0gmmemoryignore"


@pytest.mark.parametrize(
    "name, tool_input",
    [
        ("mcp__plugin_0gm-memory_0gm-memory__ask_memory", None),
        ("mcp__0gm_memory__memory_status", None),
        ("zgm_ask_memory", None),
        ("exec", 'await tools.mcp__0gm_memory__ask_memory({query: "x"})'),
        ("exec", 'await tools["0gm-memory"].ask_memory({query: "x"})'),
        # names from before the rename, as old transcripts hold them
        ("mcp__plugin_0gm-msa-memory_0gm-msa-memory__ask_memory", None),
        ("msa_ask_memory", None),
        ("exec", 'await tools.mcp__0gm_msa_memory__ask_memory({query: "x"})'),
        ("exec", 'await tools["0gm-msa-memory"].ask_memory({query: "x"})'),
    ],
)
def test_own_tools_under_new_and_old_names(name, tool_input):
    assert is_own_tool(name, tool_input)


def test_old_command_name_is_a_deprecated_alias(monkeypatch, capsys):
    from zgm_memory.entry import legacy_main, main

    monkeypatch.setenv("ZGM_MEMORY_KEY", "k")
    assert main(["status", "--json"]) == 0
    new = capsys.readouterr().out
    assert legacy_main(["status", "--json"]) == 0
    assert capsys.readouterr().out == new and new.strip().startswith("{")


def test_both_console_scripts_are_declared():
    tomllib = pytest.importorskip("tomllib")
    root = Path(__file__).resolve().parents[1]
    scripts = tomllib.loads((root / "pyproject.toml").read_text())["project"]["scripts"]
    assert scripts == {
        "0gm-memory": "zgm_memory.entry:main",
        "0gm-msa-memory": "zgm_memory.entry:legacy_main",
    }
