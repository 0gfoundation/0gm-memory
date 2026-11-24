# 0gm-msa-memory

**Long-term memory for coding agents, kept in a 0GM-MSA wallet.** Finished sessions are saved to the model's
in-model memory (secrets redacted on your machine first), and the agent can ask for the past messages that bear on a
question, quoted word for word with their dates.

[![CI](https://github.com/0gfoundation/0gm-msa-memory/actions/workflows/ci.yml/badge.svg)](https://github.com/0gfoundation/0gm-msa-memory/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/0gm-msa-memory)](https://pypi.org/project/0gm-msa-memory/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Works with Claude Code, Codex, OpenCode, Cursor, Cline, Hermes Agent and any MCP client.

<!-- mcp-name: io.github.0gfoundation/0gm-msa-memory -->

## Why

Agents forget everything between sessions. Notes files and embedding search help, but they store what someone chose
to write down or what a chunker cut out. [0GM-MSA](https://github.com/0gfoundation/0gm-msa-demos) stores past
conversations in the model's own memory, in-model memory of up to 120M tokens per wallet, and reads from it when
asked. This package is the plumbing that makes that useful to a coding agent:

- **Saves sessions without you thinking about it.** Hooks for Claude Code and Codex, a plugin for OpenCode, a
  provider for Hermes.
- **Returns evidence, not a summary.** `ask_memory` returns dated, verbatim quotes, so the agent reasons over what was
  actually said.
- **Keeps secrets on your machine.** API keys, tokens, private keys and `.env` contents are stripped before anything is
  buffered or sent.
- **Small.** One Python package, no runtime dependencies, runs with `uvx`.

## Install

You need an API key from [pc.0g.ai](https://pc.0g.ai) for a wallet that will hold only this project's memory
([why](#why-one-wallet-per-project)), Python 3.10 or later, and [uv](https://docs.astral.sh/uv/) (it provides `uvx`,
which the configs below use to run the server). Install uv with `brew install uv`, or with the one-line installer for
macOS, Linux or Windows from [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/).

Then install the command once, so the save hooks start in well under a second (agents give session-end hooks 1.5 to
3 s, and a first `uvx` run can take longer):

```sh
uv tool install 0gm-msa-memory      # without uv: pipx install 0gm-msa-memory
```

Without uv, use `pipx install 0gm-msa-memory` and, in any config below, replace `"command": "uvx", "args":
["0gm-msa-memory", "serve"]` with `"command": "0gm-msa-memory", "args": ["serve"]`. If neither is on `PATH`, the save
hooks fail with a message saying what to install; the MCP server simply does not start, and the agent shows it as
failed to connect.

<details open>
<summary><b>Claude Code</b> (plugin: MCP server and save hooks)</summary>

```text
/plugin marketplace add 0gfoundation/0gm-msa-memory
/plugin install 0gm-msa-memory@0gm-msa-memory
```

Then put the project's key in `.claude/settings.local.json` (not committed):

```json
{ "env": { "MSA_MEMORY_KEY": "<key>" } }
```

More, including setup without the plugin: [integrations/claude-code](integrations/claude-code/README.md).
</details>

<details>
<summary><b>Codex CLI</b></summary>

```sh
codex mcp add 0gm-msa-memory --env MSA_MEMORY_KEY="$MSA_MEMORY_KEY" -- uvx 0gm-msa-memory serve
```

Save hooks: merge [`hooks.json`](integrations/codex/hooks.json) and **trust them** (Codex skips untrusted hooks
silently, and `codex exec` never asks). How, and the full `env_vars` list: [integrations/codex](integrations/codex/README.md).
</details>

<details>
<summary><b>OpenCode</b> (MCP server and a save plugin)</summary>

Add the server to the project's `opencode.json`:

```json
{ "mcp": { "servers": { "0gm-msa-memory": { "type": "local", "command": ["uvx", "0gm-msa-memory", "serve"],
  "environment": { "MSA_MEMORY_KEY": "{env:MSA_MEMORY_KEY}" }, "timeout": { "execution": 300000 } } } } }
```

and copy [`integrations/opencode/plugins/0gm-msa-memory.js`](integrations/opencode/plugins/0gm-msa-memory.js) to
`.opencode/plugins/` to save sessions. Details: [integrations/opencode](integrations/opencode/README.md).
</details>

<details>
<summary><b>Cursor</b></summary>

[Add to Cursor](cursor://anysphere.cursor-deeplink/mcp/install?name=0gm-msa-memory&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyIwZ20tbXNhLW1lbW9yeSIsInNlcnZlIl0sImVudiI6eyJNU0FfTUVNT1JZX0tFWSI6IiR7ZW52Ok1TQV9NRU1PUllfS0VZfSJ9fQ==),
then set `MSA_MEMORY_KEY`. Details: [integrations/cursor](integrations/cursor/README.md).
</details>

<details>
<summary><b>Cline</b></summary>

Add to `cline_mcp_settings.json`, or ask Cline to install this repository (it follows [llms-install.md](llms-install.md)):

```json
{ "mcpServers": { "0gm-msa-memory": { "command": "uvx", "args": ["0gm-msa-memory", "serve"],
  "env": { "MSA_MEMORY_KEY": "<key>" }, "timeout": 300 } } }
```
</details>

<details>
<summary><b>Hermes Agent</b></summary>

```sh
hermes plugins install 0gfoundation/0gm-msa-memory --subdir integrations/hermes
hermes memory setup     # choose 0gm-msa-memory
```

See [integrations/hermes](integrations/hermes/README.md).
</details>

<details>
<summary><b>Any MCP client, Docker</b></summary>

```json
{ "mcpServers": { "0gm-msa-memory": { "command": "uvx", "args": ["0gm-msa-memory", "serve"],
  "env": { "MSA_MEMORY_KEY": "<key>" } } } }
```

Docker: [integrations/docker](integrations/docker/README.md).
</details>

### What each agent gets

| Agent | Ask (`ask_memory`) | Auto-save | How sessions are saved | Tested |
|---|---|---|---|---|
| Claude Code | yes | yes | `SessionEnd` and `PreCompact` hooks | real sessions, 24 Nov 2026 |
| Codex CLI | yes | yes, once the hooks are trusted | `SessionEnd` and `PreCompact` hooks on the rollout | real sessions, 24 Nov 2026 |
| OpenCode | yes | yes | plugin on the `experimental.idle` hook, `opencode session export` | real sessions, 24 Nov 2026 |
| Hermes Agent | yes (`msa_ask_memory`) | yes | memory provider, `sync_turn` | real sessions, 24 Nov 2026 |
| Cursor | yes | **no, ask only** | its chat history is not in a format this package reads | manifests only (Cursor not run) |
| Cline | yes | **no, ask only** | none | not tested |
| Other MCP clients, Docker | yes | **no, ask only** | `0gm-msa-memory save FILE` by hand, if the client writes a supported transcript | not tested |

Sessions saved from one agent can be asked about from any other on the same key.

Check it: ask your agent to run `memory_status`, or from a shell:

```sh
MSA_MEMORY_KEY=... uvx 0gm-msa-memory status
```

## How it works

```mermaid
flowchart LR
    A[Agent session ends<br/>or compacts] -->|hook| B[Read transcript<br/>Claude Code / Codex JSONL]
    B --> C[Redact secrets<br/>drop .env and key files]
    C --> D[(Local buffer<br/>per wallet)]
    D -->|over ~70K tokens| E[One multi-turn call<br/>to the 0G router]
    E --> F[(0GM-MSA wallet<br/>in-model memory)]
    G[Agent calls ask_memory] --> H[Redact query] --> I[0gm-msa-1.1-35b<br/>quotes matching messages]
    F -.-> I
    I --> J[Check quote dates<br/>against local index] --> K[Dated verbatim quotes<br/>+ matches still in the buffer]
```

MSA writes memory when the server compacts a conversation, and the server does that by itself once a plain
multi-turn call passes 65,536 tokens (`msa.auto_compact.status: "compacted"`). A shorter call, or one long message,
saves nothing. So the package buffers transcripts locally and sends the buffer as one multi-turn call once it passes
about 70K estimated tokens. Each user and assistant message carries a `[Session date: YYYY-MM-DD]` marker, so quotes
can be dated. If the server counts fewer tokens than estimated (code tokenises more compactly), nothing is lost: the
buffer is kept and sent again once it is bigger.

The newest few turns of each save stay active on the server and are not archived, so they stay in the buffer for the
next save. Until then `ask_memory` also searches the local buffer and lists matches separately.

## Tools

| Tool | What it does | Cost and time |
|---|---|---|
| `ask_memory(query)` | Asks `0gm-msa-1.1-35b` to return only verbatim quotes of relevant past messages, each with its session date, or `NO RELEVANT MESSAGES`. It doesn't answer: the agent reasons over the quotes | About $0.003 to $0.03 a call. Seconds on a small wallet, up to about 100 s on one of millions of tokens |
| `save_session(transcript_path)` | Redacts and buffers a transcript; saves to the wallet once the buffer is big enough. Re-saving a file adds only new records | Free while buffering. A 70K-token save cost $0.31 on 24 Nov 2026 ([see below](#what-does-a-typical-week-cost)) |
| `memory_status()` | What is buffered, what is saved, memories used of 64, last save, spend | Free, no network call |

The command line does the same: `0gm-msa-memory ask "..."`, `save FILE...` (or `save --claude`, `save --codex` to
backfill this folder's sessions), `status`, `hook` (for agent hooks) and `forget`. Exit codes: 0 ok, 1 bad input (for
example a missing transcript), 2 configuration (no key), 3 the router call failed (for `save`: the buffer is kept and
sent again next time). With no network the call fails at once; rate limits and server errors are retried with
backoff.

## Configuration

| Variable | Default | |
|---|---|---|
| `MSA_MEMORY_KEY` | | API key for this project's wallet. Required (or one of the next two) |
| `MSA_KEY_SERVICE` | | macOS only: name of a keychain item holding the key |
| `ZG_API_KEY` | | Used if nothing above is set |
| `MSA_MEMORY_DISABLE` | | `1` turns everything off: nothing is read or sent |
| `MSA_MEMORY_HOME` | platform data dir | Local state: `~/Library/Application Support/0gm-msa-memory`, `~/.local/share/0gm-msa-memory` or `%LOCALAPPDATA%\0gm-msa-memory` |
| `MSA_MEMORY_FLUSH_TOKENS` | `70000` | Estimated tokens per save. Larger saves use fewer of the 64 memories |
| `MSA_MEMORY_ASK_TIMEOUT`, `MSA_MEMORY_SAVE_TIMEOUT` | `300`, `600` | Seconds per call |
| `MSA_MEMORY_MAX_RETRIES` | `4` | Retries on 429 and 5xx, with backoff |
| `MSA_MEMORY_TOOL_RESULT_CHARS` | `1500` | How much of each tool result is kept |
| `MSA_MEMORY_NO_ENTROPY_REDACTION` | | `1` keeps random-looking strings that match no known secret format |
| `MSA_MEMORY_OPENCODE_BIN` | `opencode` | OpenCode binary the save worker uses to export a session |
| `MSA_MEMORY_BASE_URL`, `MSA_MEMORY_MODEL` | `https://router-api.0g.ai/v1`, `0gm-msa-1.1-35b` | |

Key order: `MSA_MEMORY_KEY`, then `MSA_KEY_SERVICE`, then a key entered in plugin settings, then `ZG_API_KEY`. The key
is only ever sent in the `Authorization` header and is never logged; local state is filed under a one-way hash of it.

### Privacy controls per project

A `.msamemoryignore` file in the project (or any parent folder):

```text
# Save nothing from this project
*

# Or: redact these strings everywhere
Acme Corp
re:CUST-\d{6}
# and drop tool output for files matching these globs
path:legal/**
path:*.sql
```

## Limits and honest numbers

Measured on test wallets; methods and raw results are in the demos repository's
[FINDINGS](https://github.com/0gfoundation/0gm-msa-demos/blob/main/docs/FINDINGS.md) (18 Nov) and
[`eval/beam/`](https://github.com/0gfoundation/0gm-msa-demos/tree/main/eval/beam).

- **Saving needs 65,536 tokens per call.** The last ~70K tokens of a project wait in the local buffer until more
  sessions arrive. `memory_status` shows how much.
- **64 memories per wallet** through this write path. Each save is one; a full wallet answers `429 "Automatic session
  quota reached"`. At the default size that is about 4.5M tokens of sessions; raise `MSA_MEMORY_FLUSH_TOKENS` (230K
  saves worked) to fit more.
- **Slow on big wallets.** A lookup took 6 to 7 s on a small wallet. On wallets of 1M to 12M tokens, a plain question
  took a median of 20 to 27 s, and the quoting lookup this package uses 55 to 101 s per question (it asked MSA one to
  four times).
- **Recall is not complete.** Canary facts asked after loading: 2 of 3 and 3 of 3 at 10M tokens, 7 of 8 at 1M.
- **Retrieval is not better than the alternatives.** On BEAM (Mem0's long-conversation benchmark) at 10M tokens, MSA
  alone scored 0.481, the quoting lookup 0.501, embedding search 0.458 and Mem0 0.443 on 40 questions; the
  differences are within noise. With the right evidence in the prompt the same answerer scored 0.748, so finding the
  evidence is still the hard part.
- **Dates in quotes.** MSA sometimes dated a quote with the day it was saved rather than the session date (1 of 3
  answers in the 18 Nov check). This package now marks every message with its date and checks each quoted line
  against a local index of what it saved, correcting the date and saying so (`date corrected by local index`). Quotes
  of sessions saved from another machine cannot be checked.
- **No per-fact delete.** You can delete everything in a wallet, not one session or fact.
- **Under load** the router can answer `429 msa_access_error`; calls are retried with backoff.

### End-to-end check (24 Nov 2026)
`scripts/live_e2e.py`, over MCP stdio on a test wallet that already held other test data: three invented sessions
(25K, 25K and 27K estimated tokens) with one fact planted in each and two fake secrets planted in the first.

| | Result |
|---|---|
| Before saving: the three questions | 0 of 3 found (`NO RELEVANT MESSAGES`, 11 to 14 s each) |
| Saving | Sessions 1 and 2 buffered; session 3 triggered one save: 672 of 674 messages archived (`compacted`, 31 s, $0.31) |
| Planted secrets | Redacted before buffering; 0 found on disk or in any request |
| After saving, a fresh process per question | 3 of 3 quoted word for word, all six quoted lines with the right session date, 6 to 7 s and $0.003 each |
| Total spend | $0.37 |

## Privacy and data

What leaves your machine, after redaction: user and assistant message text, tool calls (cut to 400 characters) and
tool results (cut to 1,500), and your `ask_memory` queries. They go to 0G's router at `router-api.0g.ai` and are stored
in your wallet's in-model memory. Thinking blocks, side chains, system reminders and the output of tool calls that
touched `.env`, key or credential files are never sent. Full detail, retention and how to wipe everything:
[PRIVACY.md](PRIVACY.md). Redaction is a strong filter, not a guarantee: see [SECURITY.md](SECURITY.md).

## FAQ

**Do I need crypto?** No. You need an API key from pc.0g.ai and credit on it. A "wallet" here is the account that
holds the memory; you never touch tokens or a blockchain.

**Why one wallet per project?** Everything in a wallet can turn up in any answer. With two long conversations in one
wallet, 7 of 20 answers about the first brought in material from the second; loaded one per wallet, the same 40
questions scored 0.664 against 0.593. The package keeps a separate buffer per key, but only separate wallets keep
memories apart.

**What is sent to 0G?** See [Privacy and data](#privacy-and-data). In short: redacted conversation text when the buffer
saves, and your questions when you ask. Nothing is sent while sessions are only buffered.

**What does a typical week cost?** Measured on 24 Nov 2026: one 70K-token save cost $0.31, and a question $0.003 to
$0.018. A busy week with 1M tokens of sessions (about 14 saves) and 30 questions comes to roughly $4.50 for saving
plus $0.10 to $0.50 for asking, so about $5. A lighter week of 300K tokens and 10 questions is about $1.40. On 18 Nov
the same kind of save cost $0.001, billed on the ~14K tokens the server kept active. Pricing for memory writes may
change before launch, and this section will be updated. `memory_status` shows what has been spent from its state folder (the CLI, MCP server and hooks share one; Hermes
keeps its own, so each reports its own spend).

**Is this RAG?** No index is built: the model reads its own memory. It is not better than embedding search on the
benchmark above; it is a different trade: nothing to host, and answers come back as dated quotes.

**Can I delete memories?** `0gm-msa-memory forget --wallet` deletes every memory in the wallet (it asks you to confirm
with the wallet id). `forget --local` deletes this machine's buffer and logs. One session or fact cannot be deleted.

**Does it work offline?** Buffering does; saving and asking need the router.

## Development

```sh
uv run --extra dev pytest          # unit tests, no network
uv run --extra dev ruff check .
MSA_MEMORY_KEY=... uv run python scripts/live_e2e.py all --out e2e-results   # live, costs under $0.50
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Licence: [MIT](LICENSE).
