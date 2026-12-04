# Cursor

## One-click install
You need [uv](https://docs.astral.sh/uv/) for `uvx`.

[Add to Cursor](cursor://anysphere.cursor-deeplink/mcp/install?name=0gm-memory&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyIwZ20tbWVtb3J5Iiwic2VydmUiXSwiZW52Ijp7IlpHTV9NRU1PUllfS0VZIjoiJHtlbnY6WkdNX01FTU9SWV9LRVl9In19)
then set `ZGM_MEMORY_KEY` in the environment Cursor starts from (shell profile or system environment). The
config reads it with `${env:ZGM_MEMORY_KEY}`, the interpolation form Cursor documents for `mcp.json`.

## Manual
Add to `.cursor/mcp.json` in the project (a wallet per project) or `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "0gm-memory": {
      "command": "uvx",
      "args": ["0gm-memory", "serve"],
      "env": { "ZGM_MEMORY_KEY": "${env:ZGM_MEMORY_KEY}" }
    }
  }
}
```

## Plugin
This folder is a Cursor plugin (`.cursor-plugin/plugin.json` + `mcp.json`), listed by the repository's
`.cursor-plugin/marketplace.json`. Its `mcp.json` uses the same `${env:ZGM_MEMORY_KEY}`, so set the variable in the
environment Cursor starts from. (Not yet tested in Cursor: whether the plugin install offers a settings screen.)

## Saving sessions
Cursor gets `ask_memory` and `memory_status`. Cursor's own chat history is not in a format this package reads yet, so
sessions are not saved automatically. Sessions from Claude Code or Codex on the same project, with the same key, are.

## Recommended project rule

Add the line from the main README's [Recommended project rule](../../README.md#recommended-project-rule) to this project's `AGENTS.md` (or a rule in `.cursor/rules`) so the agent checks
memory before changing configuration, dependencies or an earlier decision.
