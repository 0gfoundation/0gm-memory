# Claude Code plugin

Installs the MCP server (`ask_memory`, `save_session`, `memory_status`) and two hooks that save each session when it
ends (`SessionEnd`) and before it compacts (`PreCompact`).

## Install

```text
/plugin marketplace add 0gfoundation/0gm-memory
/plugin install 0gm-memory@0gm-memory
```

Claude Code asks for an optional key at install. It is kept in your system keychain and used for every project. For a
wallet per project (recommended), leave it empty and set the key in each project's `.claude/settings.local.json`,
which is not committed:

```json
{ "env": { "ZGM_MEMORY_KEY": "<key from pc.0g.ai for this project's wallet>" } }
```

`ZGM_MEMORY_KEY` wins over the plugin-wide key.

## Recommended: a persistent install for the hooks

The MCP server runs with `uvx`, which is fine: it starts once per session. The save hooks run when a session ends,
and Claude Code gives all `SessionEnd` hooks **1.5 s in total**. A first `uvx` run has to build or download the
package (2.1 s measured from a local checkout, longer from the network), so that session's save is cancelled. Install
the command once and the hook uses it (about 0.1 s):

```sh
uv tool install 0gm-memory     # or: pipx install 0gm-memory
uv tool upgrade 0gm-memory     # later, to update
```

The plugin's MCP server and hooks run the version this plugin release was tested with (`uvx 0gm-memory==0.1.1`).
The hook command tries `0gm-memory`, then `uvx 0gm-memory==0.1.1` (started in the background so that a first `uvx`
build does not count against the budget), and if neither is on `PATH` it fails with a message saying what to install. Two more safety nets:

- `CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS=5000` raises Claude Code's SessionEnd budget (set it in your shell or in the
  `env` block of settings).
- The `PreCompact` hook has no such limit and saves long sessions before they compact. A session whose save was lost
  can be recovered at any time with `0gm-memory save --claude` from the project folder; records already saved are
  skipped.

## Without the plugin

```sh
claude mcp add 0gm-memory -e ZGM_MEMORY_KEY="$ZGM_MEMORY_KEY" -- uvx 0gm-memory serve
```

and merge [`hooks/hooks.json`](hooks/hooks.json) into `.claude/settings.json` to save sessions.

## Notes
- The hook does the minimum while Claude Code waits: it reads the hook JSON, writes one line to the hook log and
  starts a detached worker that finds the transcript, resolves the key and saves. A project whose `.0gmmemoryignore`
  contains `*` starts nothing.
- The hook log is `hook.log` in the data folder (`~/Library/Application Support/0gm-memory`,
  `~/.local/share/0gm-memory` or `%LOCALAPPDATA%\0gm-memory`, or `ZGM_MEMORY_HOME`). `0gm-memory status`
  prints its path.
- Answers can take over a minute on a large wallet. If calls are cut off, raise the tool timeout:
  `MCP_TOOL_TIMEOUT=300000 claude`.
- Calls to this server's own tools, and answers that only restate memory, are not saved back into memory.

## Recommended project rule

Add the line from the main README's [Recommended project rule](../../README.md#recommended-project-rule) to this project's `CLAUDE.md` so the agent checks
memory before changing configuration, dependencies or an earlier decision.
