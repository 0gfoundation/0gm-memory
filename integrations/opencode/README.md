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
      "0gm-msa-memory": {
        "type": "local",
        "command": ["uvx", "0gm-msa-memory", "serve"],
        "environment": { "MSA_MEMORY_KEY": "{env:MSA_MEMORY_KEY}" },
        "timeout": { "execution": 300000 }
      }
    }
  }
}
```

`{env:NAME}` is OpenCode's interpolation form. The server inherits OpenCode's environment, so the other `MSA_*`
settings reach it as well. The execution timeout leaves room for slow lookups on a large wallet. With Code Mode (the
default) the agent calls the tools from a script as `tools["0gm-msa-memory"].ask_memory(...)`.

## Saving sessions
Copy [`plugins/0gm-msa-memory.js`](plugins/0gm-msa-memory.js) to `.opencode/plugins/` in the project (or
`~/.config/opencode/plugins/` for all projects), and install the command once:

```sh
uv tool install 0gm-msa-memory     # or: pipx install 0gm-msa-memory
```

The plugin registers OpenCode's `experimental.idle` session hook, which runs when a session has finished its model
work and has no pending input. It passes the session ID to `0gm-msa-memory hook` and returns. A detached worker then:

1. exports the session with `opencode session export <id> --standalone` (OpenCode keeps sessions in a database);
2. drops calls to this package's own tools and the answers of turns that only looked things up in memory;
3. redacts secrets and leaves out tool output from `.env`, key and credential files;
4. buffers the result and saves to the wallet once the buffer passes about 70K tokens;
5. deletes its temporary copy of the export.

The hook runs after every run, so a long session is saved in steps, and each later save adds only new messages. A
`.msamemoryignore` containing `*` stops it. If `opencode` is not on `PATH` for the worker, set
`MSA_MEMORY_OPENCODE_BIN`. Hook output goes to `hook.log` in the data folder (`0gm-msa-memory status` prints the
path).

Why this hook and not the `session.idle` event: `opencode run` stops its server as the session goes idle, so an event
handler may not get to run. OpenCode waits for the hook. It is marked experimental in OpenCode's plugin API, so
check it after OpenCode upgrades.
