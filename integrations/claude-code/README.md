# Claude Code plugin

Installs the MCP server (`ask_memory`, `save_session`, `memory_status`) and two hooks that save each session when it
ends (`SessionEnd`) and before it compacts (`PreCompact`).

## Install

```text
/plugin marketplace add 0gfoundation/0gm-msa-memory
/plugin install 0gm-msa-memory@0gm-msa-memory
```

Claude Code asks for an optional key at install. It is kept in your system keychain and used for every project. For a
wallet per project (recommended), leave it empty and set the key in each project's `.claude/settings.local.json`,
which is not committed:

```json
{ "env": { "MSA_MEMORY_KEY": "<key from pc.0g.ai for this project's wallet>" } }
```

`MSA_MEMORY_KEY` wins over the plugin-wide key.

## Without the plugin

```sh
claude mcp add 0gm-msa-memory -e MSA_MEMORY_KEY="$MSA_MEMORY_KEY" -- uvx 0gm-msa-memory serve
```

and merge [`hooks/hooks.json`](hooks/hooks.json) into `.claude/settings.json` to save sessions.

## Notes
- The hook reads the hook JSON on stdin and starts a detached `0gm-msa-memory save`, so it returns in well under a
  second once `uvx` has the package cached. Claude Code allows `SessionEnd` hooks 1.5 s in total. The very first run
  downloads the package and can take longer; `uv tool install 0gm-msa-memory` (then use `0gm-msa-memory hook` as the
  command) or `CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS=5000` avoids that. `PreCompact` has no such limit.
- Hook output goes to `hook.log` in the wallet's state folder (`0gm-msa-memory status` prints it).
- Answers can take over a minute on a large wallet. If calls are cut off, raise the tool timeout:
  `MCP_TOOL_TIMEOUT=300000 claude`.
- Backfill a project's earlier sessions: `0gm-msa-memory save --claude` from the project folder.
