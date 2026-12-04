# Privacy

What 0gm-memory reads, stores, sends and keeps, and how to remove it.

## What it reads
- Transcript files you or a hook point it at: Claude Code session JSONL (`~/.claude/projects/...`), Codex rollouts
  (`~/.codex/sessions/...`) or plain JSONL. With `save --claude` or `save --codex` it lists those folders to find the
  current project's sessions.
- `.0gmmemoryignore` in the project folder or its parents.
- The key from the environment, or the macOS keychain item you name in `ZGM_MEMORY_KEY_SERVICE`.

## What is kept from a transcript
Kept: user and assistant message text, a one-line summary of each tool call (up to 400 characters), and tool results
(up to 1,500 characters each).

Left out: thinking blocks, side chains (subagents), meta and command records, compaction summaries,
`<system-reminder>` and environment blocks, Codex developer messages, and the whole output of any tool call that
touched a sensitive file (`.env*`, `*.pem`, `*.key`, SSH keys, `.netrc`, `.npmrc`, `.pypirc`, credential and
service-account files, `*.tfvars`, `*.tfstate`, and your `path:` rules).

## Redaction
Before anything is written to the local buffer, and again on the exact request body before it is sent, the text is
scanned and these are replaced with `[REDACTED:<kind>]`: private key blocks; OpenAI, Anthropic, GitHub, GitLab, AWS,
Slack, Google, Stripe, Hugging Face, npm and PyPI tokens; JWTs; `0x` + 64 hex (EVM private keys, and transaction hashes
with them); bearer tokens; passwords in URLs; values assigned to names like `PASSWORD`, `SECRET`, `TOKEN`, `API_KEY`,
`PRIVATE_KEY`, `MNEMONIC` in `.env`, shell, YAML, JSON and TOML forms; long random-looking strings; and your own
literals and patterns from `.0gmmemoryignore`. Your `ask_memory` queries are redacted the same way.

## What is sent, and where
To `https://router-api.0g.ai/v1/chat/completions` (0G's router), authenticated with your key:
- **On save:** the buffered, redacted messages as one multi-turn call, plus `Reply with: OK`. Nothing is sent while the
  buffer is under the save size.
- **On ask:** your redacted question inside a fixed instruction to quote matching messages.

The server stores saved messages in your wallet's in-model memory. 0G's handling of data on its servers is covered by
0G's own terms at pc.0g.ai. Every request carries `User-Agent: 0gm-memory/<version>`. This package sends nothing anywhere else: no telemetry, no analytics, no update checks.

## What is stored on your machine
In `ZGM_MEMORY_HOME` (default: `~/Library/Application Support/0gm-memory` on macOS,
`~/.local/share/0gm-memory` on Linux, `%LOCALAPPDATA%\0gm-memory` on Windows), one folder per wallet, named by
the first 12 hex characters of a SHA-256 of the key:

| File | Contents | Kept until |
|---|---|---|
| `state.json` | The redacted buffer of messages not yet saved, ids of records already seen per transcript, a record of each save (counts, status, cost, no text) | Buffered messages leave once saved; the rest stays until you delete it |
| `dates.sqlite` | One-way 64-bit hashes of sampled six-word phrases of saved text, each with its session date. Used only to check dates in quotes. No text | Until you delete it |
| `log.jsonl` | Events: saves, asks, failures, with counts, timings and cost. No message text, no queries | Until you delete it |
| `hook.log` | One line per hook run (time, event, transcript path) and the save output | Until you delete it |

Folders are created with owner-only permissions on macOS and Linux. The key itself is never written to disk.

## Retention on the server
Saved memories expire after 30 days without use, under 0GM-2.0's memory pricing on 0G Private Computer. Until then
they stay in the wallet until the wallet is cleared. There is no per-session or per-fact delete.

## How to wipe
- Stop saving: `ZGM_MEMORY_DISABLE=1`, or `*` in the project's `.0gmmemoryignore`, or remove the hooks.
- This machine: `0gm-memory forget --local` (or delete the wallet's folder above).
- The wallet on the server: `0gm-memory forget --wallet`, which asks you to repeat the wallet id and then sends
  0GM-2.0's clear command. This deletes **every** memory in the wallet, from every project and machine that uses it, and
  cannot be undone.
