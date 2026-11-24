# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-04

First public release.

### Added
- MCP server over stdio with `ask_memory`, `save_session` and `memory_status`; standard library only, runs with
  `uvx 0gm-msa-memory`.
- Command line: `serve`, `save` (with `--claude` and `--codex` to backfill a folder's sessions), `ask`, `status`,
  `hook` and `forget`.
- Transcript parsers for Claude Code session JSONL, Codex rollouts (current and pre-2025 formats) and plain JSONL.
- Secret redaction before anything is buffered or sent, a second pass on the request body, and dropping of tool
  output from sensitive files. Per-project `.msamemoryignore` and `MSA_MEMORY_DISABLE=1`.
- Buffering to about 70K tokens before a save, retries with backoff on 429 and 5xx, no retry of a save that timed out,
  learning of the server's token count, per-wallet state in the user data folder.
- Every saved message carries its session date, and quote dates in answers are checked against a local index of
  hashed phrases. Fixes quotes dated with the day they were saved.
- Integrations: Claude Code plugin with SessionEnd and PreCompact hooks, Cursor plugin, Codex config and hooks, Cline
  install notes, Hermes Agent memory provider, MCP registry `server.json`, Dockerfile.

[Unreleased]: https://github.com/0gfoundation/0gm-msa-memory/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/0gfoundation/0gm-msa-memory/releases/tag/v0.1.0
