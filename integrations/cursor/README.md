# Cursor

## One-click install
[Add to Cursor](cursor://anysphere.cursor-deeplink/mcp/install?name=0gm-msa-memory&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyIwZ20tbXNhLW1lbW9yeSIsInNlcnZlIl0sImVudiI6eyJNU0FfTUVNT1JZX0tFWSI6IiJ9fQ==)
then paste your key into `MSA_MEMORY_KEY` in Cursor's MCP settings.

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
`.cursor-plugin/marketplace.json`. Cursor asks for `MSA_MEMORY_KEY` under Plugins, Configure.

## Saving sessions
Cursor gets `ask_memory` and `memory_status`. Cursor's own chat history is not in a format this package reads yet, so
sessions are not saved automatically. Sessions from Claude Code or Codex on the same project, with the same key, are.
