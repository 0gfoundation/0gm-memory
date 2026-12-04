# Codex CLI

## MCP server
Add [`config.toml`](config.toml) to `~/.codex/config.toml`, or run:

```sh
codex mcp add 0gm-memory --env ZGM_MEMORY_KEY="$ZGM_MEMORY_KEY" -- uvx 0gm-memory serve
```

Codex starts MCP servers with only the variables you name, so the snippet's `env_vars` lists every setting the package
reads (`ZGM_MEMORY_HOME`, `ZGM_MEMORY_DISABLE`, timeouts, ...). With `codex mcp add`, pass any you use with more
`--env` flags; otherwise the server and the hooks (which see your whole environment) can disagree, for example on
where local state lives.

Raise `tool_timeout_sec` (300 in the snippet): on a wallet of millions of tokens `ask_memory` can take 55 to 101 s.

## Saving sessions
Merge [`hooks.json`](hooks.json) into `~/.codex/hooks.json` (or `.codex/hooks.json` in a trusted project). Install the
command once so the hook starts fast (Codex gives `SessionEnd` hooks at most 3 s; a first `uvx` run can take longer):

```sh
uv tool install ./0gm-memory   # from a clone, until the PyPI release; or: pipx install ./0gm-memory
uv tool install 0gm-memory     # at release
```

The hook tries `0gm-memory`, then `uvx 0gm-memory` (in the background, so a first `uvx` build cannot overrun
the 3 s), and fails with a message saying what to install if neither
is found. It records the transcript path and starts a detached save, so Codex is not held up. If Codex sends no
`transcript_path`, the worker saves the newest rollout under `~/.codex/sessions` whose working directory is the project.

### Trusting the hooks (required)
Codex runs a hook only after you trust it, and it **skips untrusted hooks silently**: `codex exec` never asks, so
headless sessions are not saved until the hooks are trusted. Trust is tied to the hook's file, position and a hash of
its command, so trust again after `hooks.json` changes. Three ways:

1. **Interactive:** start `codex` in the project and trust the two `0gm-memory` hooks in the hooks browser
   (review, or trust all). Codex writes the result to `config.toml`.
2. **In config:** Codex stores trust as one table per hook. The key and hash come from Codex itself:

   ```sh
   printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"clientInfo":{"name":"x","version":"0"}}}' \
     '{"jsonrpc":"2.0","method":"initialized"}' '{"jsonrpc":"2.0","id":2,"method":"hooks/list","params":{}}' \
     | codex app-server | grep -o '"key":"[^"]*"\|"currentHash":"[^"]*"\|"trustStatus":"[^"]*"'
   ```

   then add, for each of the two hooks:

   ```toml
   [hooks.state."/Users/you/.codex/hooks.json:session_end:0:0"]
   trusted_hash = "sha256:<currentHash from hooks/list>"
   ```

   Running the command again shows `"trustStatus":"trusted"`. (Checked with Codex 0.167.)
3. **Automation that already vets its hooks:** `codex exec --dangerously-bypass-hook-trust ...` runs enabled hooks
   for that one invocation without stored trust.

To save past sessions, or if you prefer not to use hooks, run this from the project folder:

```sh
0gm-memory save --codex
```

It reads every rollout whose working directory is this folder (or below it). Records already buffered or saved are
skipped, so running it again is safe.

## Codex directory listing
The public Codex plugin directory needs servers that sign in with OAuth. This server authenticates with an API key in
the environment, so it is not listed there yet; install it with the snippet above.

## Recommended project rule

Add the line from the main README's [Recommended project rule](../../README.md#recommended-project-rule) to this project's `AGENTS.md` so the agent checks
memory before changing configuration, dependencies or an earlier decision.
