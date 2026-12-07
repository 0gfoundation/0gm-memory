"""Release consistency: pinned launchers and manifest versions must match the package version."""

import json
import re
from pathlib import Path

from zgm_memory import __version__

ROOT = Path(__file__).resolve().parent.parent
CLAUDE_PLUGIN = ROOT / "integrations" / "claude-code" / ".claude-plugin" / "plugin.json"
CLAUDE_HOOKS = ROOT / "integrations" / "claude-code" / "hooks" / "hooks.json"
CURSOR_PLUGIN = ROOT / "integrations" / "cursor" / ".cursor-plugin" / "plugin.json"


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_claude_plugin_mcp_server_pins_the_package_version():
    args = _load(CLAUDE_PLUGIN)["mcpServers"]["0gm-memory"]["args"]
    assert args[0] == f"0gm-memory=={__version__}"


def test_claude_hooks_pin_the_package_version():
    commands = [
        hook["command"]
        for entries in _load(CLAUDE_HOOKS)["hooks"].values()
        for entry in entries
        for hook in entry["hooks"]
    ]
    assert commands
    for command in commands:
        launches = re.findall(r"\buvx (0gm-memory\S*)", command)
        assert launches, command
        assert all(spec == f"0gm-memory=={__version__}" for spec in launches), launches


def test_manifest_versions_match_the_package_version():
    versions = {
        "claude plugin": _load(CLAUDE_PLUGIN)["version"],
        "cursor plugin": _load(CURSOR_PLUGIN)["version"],
        "server.json": _load(ROOT / "server.json")["version"],
        "server.json package": _load(ROOT / "server.json")["packages"][0]["version"],
    }
    assert versions == dict.fromkeys(versions, __version__)


def test_docker_tools_json_matches_the_server_tools():
    from zgm_memory.mcp_server import TOOLS

    docker = _load(ROOT / "integrations" / "docker" / "tools.json")
    assert [t["name"] for t in docker] == [t["name"] for t in TOOLS]
    for listed, served in zip(docker, TOOLS, strict=True):
        assert listed["description"] == served["description"], listed["name"]
        assert [a["name"] for a in listed["arguments"]] == list(served["inputSchema"].get("properties", {}))
