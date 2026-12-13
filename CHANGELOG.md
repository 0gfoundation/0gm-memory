# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed
- The Hermes provider no longer restarts record numbering when a session resumes.
  Replaying a turn with the same durable message IDs no longer adds it twice.
  See the [identity and upgrade notes](integrations/hermes/README.md#resuming-a-session).

## [0.1.1] - 2026-12-09

### Security
- The router client no longer follows HTTP redirects. A 3xx is returned as an error instead, so the Bearer key is
  never re-sent to another URL (requested in the Hermes plugin catalog review).

### Changed
- The Claude Code plugin pins the package it runs: `uvx 0gm-memory==0.1.1` for the MCP server and in both save hooks,
  as Anthropic's plugin directory requires. The pin is bumped each release (see CONTRIBUTING), and
  `tests/test_manifests.py` fails if a pin or a manifest version differs from the package version.

### Added
- README: a "Try it on Glama" section with the Glama listing card (tools, quality score, MCP Inspector), and a
  PyPI version badge.
- `glama.json` naming the maintainer, so the Glama listing can be claimed (Glama asks for it when an organisation
  owns the repository).
- Logo: the 0G Foundation mark (400x400 PNG) in `assets/logo.png`, referenced as `icon` in the Claude Code plugin,
  `logo` in the Cursor plugin, `icons` in `server.json`, and shown small in the README. The Claude Code and Cursor
  plugins carry their own copy because both resolve the path inside the plugin folder. The Cursor plugin also gets
  a `displayName`.

### Fixed
- The `ask_memory` tool description (MCP server, Hermes plugin and the Docker `tools.json`) still said $0.003 to
  $0.03 per call. It now says a few cents per call, about $0.07 on 0GM-2.0, matching the README. A test keeps the
  Docker `tools.json` in step with the server's tools.
- Docker MCP Registry draft (`integrations/docker/server.yaml`): logo URL and a named volume for `/data`.
- ClawHub: `integrations/claude-code/assets/icon.png` (the same logo), the file name ClawHub reads for a bundle plugin.
- Hermes install command: `hermes plugins install 0gfoundation/0gm-memory/integrations/hermes`. The documented
  `--subdir` flag does not exist in Hermes and the command failed.
- `integrations/hermes/catalog-entry.yaml` now matches the entry prepared for the Hermes plugin catalog.
- `llms-install.md` quoted an old cost per question ($0.003 to $0.03). It now gives about $0.07 per question and about
  $0.28 per save on 0GM-2.0, with a link to the README's Cost section.

## [0.1.0] - 2026-12-05

First public release, on PyPI as `0gm-memory`. Long-term memory for coding agents in 0GM-2.0's in-model memory
(0GM-CMSA): an MCP server, a command line and save hooks for Claude Code, Codex, OpenCode, Hermes Agent, Cursor and
Cline. The default model id is `0gm-2.0`. Below are the initial feature set, then the changes made before release
(the rename from `0gm-msa-memory` and fixes from real-agent tests).

### Added (initial feature set)
- MCP server over stdio with `ask_memory`, `save_session` and `memory_status`; standard library only, runs with
  `uvx 0gm-memory`.
- Command line: `serve`, `save` (with `--claude` and `--codex` to backfill a folder's sessions), `ask`, `status`,
  `hook` and `forget`.
- Transcript parsers for Claude Code session JSONL, Codex rollouts (current and pre-2025 formats) and plain JSONL.
- Secret redaction before anything is buffered or sent, a second pass on the request body, and dropping of tool
  output from sensitive files. Per-project `.0gmmemoryignore` and `ZGM_MEMORY_DISABLE=1`.
- Buffering to about 70K tokens before a save, retries with backoff on 429 and 5xx, no retry of a save that timed out,
  learning of the server's token count, per-wallet state in the user data folder.
- Every saved message carries its session date, and quote dates in answers are checked against a local index of
  hashed phrases. Fixes quotes dated with the day they were saved.
- Integrations: Claude Code plugin with SessionEnd and PreCompact hooks, Cursor plugin, Codex config and hooks, Cline
  install notes, Hermes Agent memory provider, MCP registry `server.json`, Dockerfile.

### Changed
- The default model id is now `0gm-2.0` (0GM-2.0 is live on 0G Private Computer), replacing the preview id
  `0gm-msa-1.1-35b`. `ZGM_MEMORY_MODEL` still overrides it. In testing, memories saved
  under the preview id were not returned under `0gm-2.0`.
- Docs: a recommended project rule for `CLAUDE.md` / `AGENTS.md` (check `ask_memory` before changing configuration,
  dependencies or an earlier decision; stop and ask on a conflict), linked from each integration README.
- Docs: PRIVACY.md states that requests carry `User-Agent: 0gm-memory/<version>`.
- Docs: install from PyPI (`uv tool install 0gm-memory`, `pipx install 0gm-memory` or `uvx 0gm-memory`) in the
  README and every integration README; installing from source is now a contributing note.
- Docs: memories expire after 30 days without use, matching 0GM-2.0's memory pricing (PRIVACY.md previously said
  there was no expiry).
- Docs: wallet capacity is stated as up to 120M tokens of memory; the 64-save figure from preview testing is no
  longer described as a limit.

Fixes from real-agent tests in Claude Code, Codex, OpenCode and Hermes (24 Nov 2026).

### Added
- OpenCode: MCP config snippet and a save plugin (`integrations/opencode`). The plugin uses OpenCode's
  `experimental.idle` session hook; a detached worker reads the session from OpenCode's database (falling back to
  `opencode session export`) and saves it. New parser for OpenCode sessions; `OPENCODE_DB`, `ZGM_MEMORY_OPENCODE_BIN`.
- `save --opencode` saves a project's past OpenCode sessions straight from OpenCode's database (read-only), skipping
  subagent sessions; it falls back to `opencode session list` and `session export`. `--since YYYY-MM-DD` and
  `--session ID` narrow `--claude`, `--codex` and `--opencode`. OpenCode sessions are keyed by session id and their
  tool records by call id, so the plugin and the backfill never buffer a session twice.
- README rewritten: a 15-second sequence diagram, a before/after exchange, a per-agent support matrix (ask,
  auto-save, tested in a real session), a from-source quick start, per-agent install, tools and commands tables,
  BEAM-10M and real-session results with a chart, privacy, cost, limits and FAQ.

### Changed
- Renamed to `0gm-memory` (repository `0gfoundation/0gm-memory`, registry id `io.github.0gfoundation/0gm-memory`,
  MCP server and plugin name `0gm-memory`, Hermes tools `zgm_ask_memory` and `zgm_memory_status`). The Python import
  package is `zgm_memory`, since an identifier cannot start with a digit. Settings are `ZGM_MEMORY_*` (the keychain
  item is `ZGM_MEMORY_KEY_SERVICE`) and the ignore file is `.0gmmemoryignore`. The old names still work: `MSA_MEMORY_*`
  and `MSA_KEY_SERVICE` are read as fallbacks (the new name wins), `.msamemoryignore` is still read, `0gm-msa-memory`
  remains as a deprecated alias command, and the old data folder (`0gm-msa-memory`, and `$HERMES_HOME/0gm-msa-memory`)
  is copied to the new one on first run and left in place. Transcripts that call the tools by their old names are
  still recognised, so old memory lookups are never saved back.
- Naming: the model is 0GM-2.0 and its memory 0GM-CMSA ("0GM-CMSA memory", or "0GM-2.0's in-model memory"),
  across the README, docs, manifests, `server.json`, `plugin.yaml`, tool descriptions, CLI help and messages. The
  `ask_memory` footer reads `[0GM-CMSA: memory tool ...]`; transcripts with the old footer or tool description are
  still recognised and not saved back.
- Hooks prefer a persistent install (`uv tool install` / `pipx install 0gm-memory`) and fall back to `uvx`; if
  neither is on `PATH` they fail with a message saying what to install. The `uvx` fallback starts in the background,
  so a first build (1 to 2 s) no longer overruns Claude Code's 1.5 s SessionEnd budget (it used to, and that session
  was not saved).
- The `hook` command does the minimum while the agent waits: read the hook JSON, check opt-out, log one line and
  start a detached worker. Finding a Codex rollout and resolving the key (including the macOS keychain) moved to the
  worker. One `hook.log` in the data folder, rotated at 1 MB; `status` prints its path.
- `save` exits 3 when the save to the wallet fails (buffer kept) and 1 for a bad transcript; it used to exit 0.
- With no network (DNS failure, connection refused) calls fail at once instead of retrying for about 30 s; 429 and
  5xx are still retried. A lookup that times out is not retried (it could take 25 minutes).
- Local buffer matches show the whole message up to 1,000 characters, centred on the match (was about 360).
- `memory_status` says its numbers cover one state folder (Hermes keeps its own).
- Codex: `env_vars` lists every setting the package reads, so the MCP server and the hooks agree.
- Cursor: `${env:ZGM_MEMORY_KEY}` everywhere, the interpolation form Cursor documents.
- Hermes: clearer message when the `0gm-memory` package is missing.

### Fixed
- Memory lookups were saved back into memory and came back in later lookups as if they were original work. Calls to
  `ask_memory` / `memory_status` / `save_session` and their results are now dropped from Claude Code, Codex and
  Hermes sessions, and so is the answer in a turn whose only tool calls were these (Codex script calls, `wait` polls
  and tool-schema listings included).
- `log.jsonl` flush events lost their ISO timestamp to the flush record's float.
- A save held the state lock during the network call (up to 600 s), so `ask_memory` and other saves waited for it.
  The lock is now held only to plan and apply a save; a separate flush lock stops two processes sending the same
  window.
- Short quotes could not be date-checked: messages up to 300 words now index every phrase.
- Redaction: a password or key said in a sentence ("the wifi password is ...") is redacted; counts and limits named
  after secrets (`"original_token_count": 1234`) are not.
- Local buffer search ignored decisions when the query was wordy ("find dated verbatim messages explaining ...") or
  used a 3-letter acronym such as UTC.
- `state.json` is fsynced before replacing the old file; Codex rollouts match the project case-insensitively on
  Windows.

### Documentation
- README: how to get uv, the persistent install for hooks, running without uv (pipx), exit codes.
- Codex: hooks run only once trusted and `codex exec` never asks; how to trust them (interactive hooks browser,
  `[hooks.state."<key>"] trusted_hash`, `--dangerously-bypass-hook-trust` for automation).
- Claude Code: `CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS`, PreCompact and `save --claude` as safety nets.
- Hermes: the `python_dependencies` package comes from PyPI through Hermes's plugin manager.

[Unreleased]: https://github.com/0gfoundation/0gm-memory/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/0gfoundation/0gm-memory/releases/tag/v0.1.0
