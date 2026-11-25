from __future__ import annotations

import sys
import urllib.error

import pytest

from msa_memory.client import RouterError
from msa_memory.config import (
    ConfigError,
    Settings,
    data_root,
    find_ignore_file,
    load_project_rules,
    parse_ignore,
    resolve_key,
    wallet_id,
)
from msa_memory.dateindex import DateIndex

from .conftest import FakeTransport, answer

# ---------- client ----------


def test_retry_then_success(make_client):
    tr = FakeTransport([(502, {}), (500, {"error": "x"}), (200, answer("hi"))])
    r = make_client(tr).chat("m", [{"role": "user", "content": "q"}], max_tokens=10, timeout=5)
    assert r.text == "hi" and len(tr.requests) == 3
    assert r.usd == pytest.approx(0.003)
    assert r.tool_called == "memory_search" and r.read_documents == 2


def test_gives_up_after_max_retries(make_client):
    tr = FakeTransport([(503, {})] * 5)
    with pytest.raises(RouterError) as e:
        make_client(tr).chat("m", [], max_tokens=10, timeout=5)
    assert e.value.status == 503 and len(tr.requests) == 3


def test_bad_request_not_retried(make_client):
    tr = FakeTransport([(400, {"error": {"message": "bad model"}})])
    with pytest.raises(RouterError, match="bad model"):
        make_client(tr).chat("m", [], max_tokens=10, timeout=5)
    assert len(tr.requests) == 1


def test_network_error_retried(make_client):
    tr = FakeTransport([urllib.error.URLError("connection refused"), (200, answer("ok"))])
    assert make_client(tr).chat("m", [], max_tokens=10, timeout=5).text == "ok"


@pytest.mark.parametrize(
    "err",
    [
        urllib.error.URLError(__import__("socket").gaierror(8, "nodename nor servname provided")),
        urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")),
        ConnectionRefusedError(61, "Connection refused"),
    ],
)
def test_no_network_fails_at_once(make_client, err):
    tr = FakeTransport([err, (200, answer("ok"))])
    slept = []
    c = make_client(tr)
    c.sleep = slept.append
    with pytest.raises(RouterError) as e:
        c.chat("m", [], max_tokens=10, timeout=5)
    assert "network error" in str(e.value) and len(tr.requests) == 1 and slept == []


def test_error_message_never_contains_key(make_client):
    tr = FakeTransport([(401, {"error": {"message": "invalid"}})])
    with pytest.raises(RouterError) as e:
        make_client(tr).chat("m", [], max_tokens=10, timeout=5)
    assert "test-key" not in str(e.value)


# ---------- config ----------


def test_key_order(monkeypatch):
    with pytest.raises(ConfigError, match="MSA_MEMORY_KEY"):
        resolve_key()
    monkeypatch.setenv("ZG_API_KEY", "zg")
    assert resolve_key() == ("zg", "ZG_API_KEY")
    monkeypatch.setenv("CLAUDE_PLUGIN_OPTION_MSA_MEMORY_KEY", "pl")
    assert resolve_key() == ("pl", "plugin settings")
    monkeypatch.setenv("MSA_MEMORY_KEY", "mm")
    assert resolve_key() == ("mm", "MSA_MEMORY_KEY")


def test_keychain_only_on_macos(monkeypatch):
    monkeypatch.setenv("MSA_KEY_SERVICE", "item")
    monkeypatch.setattr("sys.platform", "linux")
    with pytest.raises(ConfigError, match="macOS"):
        resolve_key()


def test_settings_validation(monkeypatch):
    monkeypatch.setenv("MSA_MEMORY_KEY", "k")
    assert Settings.from_env().flush_tokens == 70_000
    monkeypatch.setenv("MSA_MEMORY_FLUSH_TOKENS", "1000")
    with pytest.raises(ConfigError, match="threshold"):
        Settings.from_env()
    monkeypatch.setenv("MSA_MEMORY_FLUSH_TOKENS", "abc")
    with pytest.raises(ConfigError, match="whole number"):
        Settings.from_env()
    monkeypatch.delenv("MSA_MEMORY_FLUSH_TOKENS")
    monkeypatch.setenv("MSA_MEMORY_BASE_URL", "http://example.com/v1")
    with pytest.raises(ConfigError, match="https"):
        Settings.from_env()


def test_settings_repr_hides_key(monkeypatch):
    monkeypatch.setenv("MSA_MEMORY_KEY", "very-secret-value")
    assert "very-secret-value" not in repr(Settings.from_env())


def test_wallet_dir_is_per_key_and_under_data_root(tmp_path):
    a, b = Settings(key="a"), Settings(key="b")
    assert a.wallet_dir != b.wallet_dir
    assert a.wallet == wallet_id("a") and len(a.wallet) == 12
    assert str(a.wallet_dir).startswith(str(data_root()))


@pytest.mark.skipif(sys.platform == "win32", reason="pathlib cannot build POSIX paths on Windows")
def test_data_root_platforms(monkeypatch, tmp_path):
    monkeypatch.delenv("MSA_MEMORY_HOME")
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("os.name", "posix")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert data_root() == tmp_path / "xdg" / "0gm-msa-memory"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows data directory")
def test_data_root_windows(monkeypatch, tmp_path):
    monkeypatch.delenv("MSA_MEMORY_HOME")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert data_root() == tmp_path / "local" / "0gm-msa-memory"


def test_ignore_file(tmp_path):
    (tmp_path / ".msamemoryignore").write_text("# c\nAcme Corp\nre:INV-\\d+\npath:legal/**\n")
    sub = tmp_path / "a" / "b"
    sub.mkdir(parents=True)
    assert find_ignore_file(sub) == tmp_path / ".msamemoryignore"
    r = load_project_rules(sub)
    assert (
        r.literals == ["Acme Corp"] and r.patterns[0].pattern == "INV-\\d+" and r.path_globs == ["legal/**"]
    )
    assert not r.opted_out
    assert parse_ignore("*").opted_out
    with pytest.raises(ConfigError):
        parse_ignore("re:(")


# ---------- date index ----------


def test_date_index_corrects_wrong_dates(tmp_path):
    idx = DateIndex(tmp_path / "d.sqlite")
    said = "Found it: kestrel-proxy already listens on 8080 on staging. I moved the Brindlemoor ingest worker to port 7431 in ingest/config.toml and updated the health check in deploy/staging.yaml to match."
    other = "Set the environment variable BRM_SHADOW_LEDGER_TAP=1 before starting the service. The shadow ledger writer reads only that variable."
    idx.add([(said, "2026-10-02"), (other, "2026-10-09")])
    answer_text = "\n".join(
        [
            f'[2026-11-18] Assistant: "{said}"',
            f'[2026-10-09] Assistant: "{other}"',
            '[2026-11-18] User: "something never saved from this machine at all, so no index entry"',
            "plain line",
        ]
    )
    fixed, n = idx.correct(answer_text)
    lines = fixed.splitlines()
    assert n == 1
    assert lines[0].startswith("[2026-10-02] Assistant:") and "0GM-2.0 said 2026-11-18" in lines[0]
    assert lines[1] == f'[2026-10-09] Assistant: "{other}"'
    assert lines[2].startswith("[2026-11-18]") and lines[3] == "plain line"


def test_date_index_handles_elided_quotes(tmp_path):
    idx = DateIndex(tmp_path / "d.sqlite")
    text = " ".join(f"word{i}" for i in range(80))
    idx.add([(text, "2026-01-05")])
    quote = (
        " ".join(f"word{i}" for i in range(0, 30)) + " [...] " + " ".join(f"word{i}" for i in range(50, 80))
    )
    assert idx.date_of(quote)[0] == "2026-01-05"


def test_date_index_empty(tmp_path):
    idx = DateIndex(tmp_path / "none.sqlite")
    assert idx.correct('[2026-01-01] User: "x"') == ('[2026-01-01] User: "x"', 0)


def test_codex_snippet_passes_every_setting_the_package_reads():
    """Codex gives MCP servers only the variables in env_vars; a setting missing there splits server and hooks."""
    import re
    from pathlib import Path

    tomllib = pytest.importorskip("tomllib")  # Python 3.11+

    root = Path(__file__).resolve().parents[1]
    cfg = tomllib.loads((root / "integrations" / "codex" / "config.toml").read_text())
    passed = set(cfg["mcp_servers"]["0gm-msa-memory"]["env_vars"])
    read = set()
    for f in (root / "src" / "msa_memory").glob("*.py"):
        read |= set(re.findall(r"[\"']((?:MSA_[A-Z_]+)|ZG_API_KEY)[\"']", f.read_text()))
    # set by the Claude Code plugin / not a variable / read only by the hook worker for OpenCode
    read -= {"MSA_MEMORY_PLUGIN_KEY", "MSA_CLEAR_MEMORY", "MSA_MEMORY_OPENCODE_BIN"}
    assert read <= passed, sorted(read - passed)


def test_cursor_configs_use_one_documented_interpolation_form():
    """Cursor documents ${env:NAME} for mcp.json; the plugin file, the README block and the deeplinks must agree."""
    import base64
    import json
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    plugin = json.loads((root / "integrations" / "cursor" / "mcp.json").read_text())
    assert plugin["mcpServers"]["0gm-msa-memory"]["env"]["MSA_MEMORY_KEY"] == "${env:MSA_MEMORY_KEY}"
    docs = (root / "README.md").read_text() + (root / "integrations" / "cursor" / "README.md").read_text()
    links = re.findall(r"cursor-deeplink/mcp/install\?name=0gm-msa-memory&config=([A-Za-z0-9+/=]+)", docs)
    assert len(links) >= 2
    for b in links:
        assert json.loads(base64.b64decode(b))["env"]["MSA_MEMORY_KEY"] == "${env:MSA_MEMORY_KEY}"
    assert "${MSA_MEMORY_KEY}" not in docs
