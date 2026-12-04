# OpenCode

Gives OpenCode `ask_memory` and `memory_status`, and saves each session when it goes idle. Checked with OpenCode
2.4.0.

## MCP server
Add [`opencode.json`](opencode.json) to the project's `opencode.json` (a wallet per project) or to
`~/.config/opencode/opencode.json`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "0gm-memory": {
        "type": "local",
        "command": ["uvx", "0gm-memory", "serve"],
        "environment": { "ZGM_MEMORY_KEY": "{env:ZGM_MEMORY_KEY}" },
        "timeout": { "execution": 300000 }
      }
    }
  }
}
```

`{env:NAME}` is OpenCode's interpolation form. The server inherits OpenCode's environment, so the other `ZGM_MEMORY_*`
settings reach it as well. The execution timeout leaves room for slow lookups on a large wallet. With Code Mode (the
default) the agent calls the tools from a script as `tools["0gm-memory"].ask_memory(...)`.

## Saving past sessions
From the project folder:

```sh
0gm-memory save --opencode                     # every session for this folder
0gm-memory save --opencode --since 2026-11-01  # updated since then (UTC)
0gm-memory save --opencode --session ses_...   # one session
```

Subagent sessions are skipped. Running it again, or after the plugin has saved a session, adds only messages not
saved before.

## Saving sessions
Copy [`plugins/0gm-memory.js`](plugins/0gm-memory.js) to `.opencode/plugins/` in the project (or
`~/.config/opencode/plugins/` for all projects), and install the command once:

```sh
uv tool install ./0gm-memory   # from a clone, until the PyPI release; or: pipx install ./0gm-memory
uv tool install 0gm-memory     # at release
```

The plugin registers OpenCode's `experimental.idle` session hook, which runs when a session has finished its model
work and has no pending input. It passes the session ID to `0gm-memory hook` and returns. A detached worker then:

1. reads the session from OpenCode's database (`opencode.db` in its data folder, read-only), or, if that is missing
   or in a layout it does not know, from `opencode session export <id> --standalone`;
2. drops calls to this package's own tools and the answers of turns that only looked things up in memory;
3. redacts secrets and leaves out tool output from `.env`, key and credential files;
4. buffers the result and saves to the wallet once the buffer passes about 70K tokens.

The hook runs after every run, so a long session is saved in steps, and each later save adds only new messages. A
`.0gmmemoryignore` containing `*` stops it. The database is found at `OPENCODE_DB`, else `$XDG_DATA_HOME/opencode/opencode.db` (default
`~/.local/share`); if the fallback needs `opencode` and it is not on `PATH`, set `ZGM_MEMORY_OPENCODE_BIN`. Hook output goes to `hook.log` in the data folder (`0gm-memory status` prints the
path).

Why this hook and not the `session.idle` event: `opencode run` stops its server as the session goes idle, so an event
handler may not get to run. OpenCode waits for the hook. It is marked experimental in OpenCode's plugin API, so
check it after OpenCode upgrades.

## Recommended project rule

Add the line from the main README's [Recommended project rule](../../README.md#recommended-project-rule) to this project's `AGENTS.md` so the agent checks
memory before changing configuration, dependencies or an earlier decision.
