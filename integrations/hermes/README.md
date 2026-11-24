# 0GM-MSA memory for Hermes Agent

A Hermes memory provider. Conversations are saved to a 0G wallet's in-model memory, and the agent gets a tool that
returns dated, verbatim quotes of the past messages relevant to a question.

## Install

```sh
hermes plugins install 0gfoundation/0gm-msa-memory --subdir integrations/hermes   # until it is in the catalog
hermes memory setup          # choose 0gm-msa-memory, paste the key from https://pc.0g.ai
```

Use a wallet that holds only this profile's memory: everything in a wallet can turn up in any answer.

## What it does
- **Saving.** After each completed turn (`sync_turn`, in a background thread) the user and assistant text is
  redacted for secrets and added to a local buffer in `$HERMES_HOME/0gm-msa-memory/`. When the buffer passes about
  70K tokens it is sent to the 0G router as one multi-turn call, which the server archives into memory. Only the
  primary agent saves: subagents, cron runs and flush contexts do not.
- **Recall.** Tools `msa_ask_memory(query)` and `msa_memory_status()`. Hermes keeps its own buffer and spend
  under `$HERMES_HOME/0gm-msa-memory/`, separate from the CLI and other agents on the same wallet, so
  `msa_memory_status` reports Hermes's share only, and a lookup lists matches from Hermes's buffer only. There is no automatic prefetch: a lookup takes
  seconds on a small wallet and up to about 100 s on one of millions of tokens, too slow for every turn.
- **Opting out.** A `.msamemoryignore` containing `*` in the session's working directory (or a parent) stops saving;
  other lines add redaction rules. `MSA_MEMORY_DISABLE=1` turns everything off.

## Disclosure
- Network: user and assistant turn text, after redaction, is sent to `https://router-api.0g.ai/v1/chat/completions`
  (0G's router) when the buffer flushes, and each `msa_ask_memory` query is sent there too. Tool calls and tool
  results in `messages` are not sent.
- Local storage under `$HERMES_HOME/0gm-msa-memory/`: the unsent buffer, a log of saves and asks (no message text), and
  one-way hashes of saved text used to check quote dates.
- No telemetry, no self-updater, no background daemon beyond one short-lived save thread per turn.
- Credentials: `MSA_MEMORY_KEY` through Hermes's secret scope only.

## Limits
See the main [README](../../README.md#limits): saving needs 65,536 tokens per call, a wallet takes 64 saves, there is
no per-fact delete, and recall is not complete.
