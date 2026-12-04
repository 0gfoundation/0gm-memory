# 0GM-CMSA memory for Hermes Agent

A Hermes memory provider. Conversations are saved to 0GM-2.0's in-model memory (0GM-CMSA), and the agent gets a tool that
returns dated, verbatim quotes of the past messages relevant to a question.

## Install

```sh
hermes plugins install 0gfoundation/0gm-memory --subdir integrations/hermes   # until it is in the catalog
hermes memory setup          # choose 0gm-memory, paste the key from https://pc.0g.ai
```

Use a wallet that holds only this profile's memory: everything in a wallet can turn up in any answer.

## The Python dependency
The provider imports the `0gm-memory` package, declared in [`plugin.yaml`](plugin.yaml) as
`python_dependencies: 0gm-memory>=0.1,<0.2`. Hermes's plugin manager is what installs declared dependencies into
Hermes's environment, from PyPI, so the package must be published there before this plugin works from a plain
`hermes plugins install`. Until then, or offline, install it into the Python that runs Hermes yourself (for example
from a checkout: `<hermes python> -m pip install /path/to/0gm-memory`). If it is missing, `hermes memory status`
shows the provider as unavailable with that reason.

## What it does
- **Saving.** After each completed turn (`sync_turn`, in a background thread) the user and assistant text is
  redacted for secrets and added to a local buffer in `$HERMES_HOME/0gm-memory/`. When the buffer passes about
  70K tokens it is sent to the 0G router as one multi-turn call, which the server archives into memory. Only the
  primary agent saves: subagents, cron runs and flush contexts do not.
- **Recall.** Tools `zgm_ask_memory(query)` and `zgm_memory_status()`. Hermes keeps its own buffer and spend
  under `$HERMES_HOME/0gm-memory/`, separate from the CLI and other agents on the same wallet, so
  `zgm_memory_status` reports Hermes's share only, and a lookup lists matches from Hermes's buffer only. There is no automatic prefetch: a lookup takes
  seconds on a small wallet and up to about 100 s on one of millions of tokens, too slow for every turn.
- **Opting out.** A `.0gmmemoryignore` containing `*` in the session's working directory (or a parent) stops saving;
  other lines add redaction rules. `ZGM_MEMORY_DISABLE=1` turns everything off.

## Disclosure
- Network: user and assistant turn text, after redaction, is sent to `https://router-api.0g.ai/v1/chat/completions`
  (0G's router) when the buffer flushes, and each `zgm_ask_memory` query is sent there too. Tool calls and tool
  results in `messages` are not sent.
- Local storage under `$HERMES_HOME/0gm-memory/`: the unsent buffer, a log of saves and asks (no message text), and
  one-way hashes of saved text used to check quote dates.
- No telemetry, no self-updater, no background daemon beyond one short-lived save thread per turn.
- Credentials: `ZGM_MEMORY_KEY` through Hermes's secret scope only.

## Limits
See the main [README](../../README.md#limits): saving needs 65,536 tokens per call, a wallet holds up to 120M tokens
of memory, memories expire after 30 days without use, there is no per-fact delete, and recall is not complete.

## Upgrading from 0gm-msa-memory

The provider is now named `0gm-memory` (plugin folder `plugins/0gm-memory`, `memory.provider: 0gm-memory`) and its
tools are `zgm_ask_memory` and `zgm_memory_status`. A key saved as `MSA_MEMORY_KEY` is still read, and on first start
the old `$HERMES_HOME/0gm-msa-memory/` folder is copied to `$HERMES_HOME/0gm-memory/`; the old one is left as it was.

## Recommended project rule

Add the line from the main README's [Recommended project rule](../../README.md#recommended-project-rule) to this project's `AGENTS.md` so the agent checks
memory before changing configuration, dependencies or an earlier decision.
