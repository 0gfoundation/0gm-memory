# Codex CLI

## MCP server
Add [`config.toml`](config.toml) to `~/.codex/config.toml`, or run:

```sh
codex mcp add 0gm-msa-memory --env MSA_MEMORY_KEY="$MSA_MEMORY_KEY" -- uvx 0gm-msa-memory serve
```

Raise `tool_timeout_sec` (300 in the snippet): on a wallet of millions of tokens `ask_memory` can take 55 to 101 s.

## Saving sessions
Codex hooks can save each session as it ends. Merge [`hooks.json`](hooks.json) into `~/.codex/hooks.json` (or
`.codex/hooks.json` in a trusted project) and approve the hooks when Codex asks. The hook starts a detached save and
returns at once; Codex gives `SessionEnd` hooks at most 3 s. If Codex sends no `transcript_path`, the hook saves the
newest rollout under `~/.codex/sessions` whose working directory is the project.

To save past sessions, or if you prefer not to use hooks, run this from the project folder:

```sh
0gm-msa-memory save --codex
```

It reads every rollout whose working directory is this folder (or below it). Records already buffered or saved are
skipped, so running it again is safe.

## Codex directory listing
The public Codex plugin directory needs servers that sign in with OAuth. This server authenticates with an API key in
the environment, so it is not listed there yet; install it with the snippet above.
