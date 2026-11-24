# Cursor

## One-click install
You need [uv](https://docs.astral.sh/uv/) for `uvx`.

[Add to Cursor](cursor://anysphere.cursor-deeplink/mcp/install?name=0gm-msa-memory&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyIwZ20tbXNhLW1lbW9yeSIsInNlcnZlIl0sImVudiI6eyJNU0FfTUVNT1JZX0tFWSI6IiR7ZW52Ok1TQV9NRU1PUllfS0VZfSJ9fQ==)
then set `MSA_MEMORY_KEY` in the environment Cursor starts from (shell profile or system environment). The
config reads it with `${env:MSA_MEMORY_KEY}`, the interpolation form Cursor documents for `mcp.json`.

## Manual
Add to `.cursor/mcp.json` in the project (a wallet per project) or `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "0gm-msa-memory": {
      "command": "uvx",
      "args": ["0gm-msa-memory", "serve"],
      "env": { "MSA_MEMORY_KEY": "${env:MSA_MEMORY_KEY}" }
    }
  }
}
```

## Plugin
This folder is a Cursor plugin (`.cursor-plugin/plugin.json` + `mcp.json`), listed by the repository's
`.cursor-plugin/marketplace.json`. Its `mcp.json` uses the same `${env:MSA_MEMORY_KEY}`, so set the variable in the
environment Cursor starts from. (Not yet tested in Cursor: whether the plugin install offers a settings screen.)

## Saving sessions
Cursor gets `ask_memory` and `memory_status`. Cursor's own chat history is not in a format this package reads yet, so
sessions are not saved automatically. Sessions from Claude Code or Codex on the same project, with the same key, are.
