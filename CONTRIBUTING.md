# Contributing

Thanks for helping. Bug reports, transcript formats we do not read yet, and redaction misses are especially welcome.

## Set up

```sh
git clone https://github.com/0gfoundation/0gm-memory
cd 0gm-memory
uv run --extra dev pytest        # creates .venv and runs the unit tests
```

## Before you open a pull request
- `uv run --extra dev ruff check . && uv run --extra dev ruff format --check .`
- `uv run --extra dev pytest`: unit tests make no network calls and need no key.
- Add a test for the change. For redaction, build fake secrets at run time (see `tests/test_redact.py`) so no
  secret-shaped string is committed.
- Keep runtime dependencies at zero unless there is a strong reason; say why in the pull request.
- Update `CHANGELOG.md` under Unreleased, and the README if behaviour or numbers change.

## Releasing
The Claude Code plugin runs a pinned package, because Anthropic's plugin directory requires launchers to pin an exact
version: `uvx 0gm-memory==X.Y.Z` in `integrations/claude-code/.claude-plugin/plugin.json` (`mcpServers` args) and
in both commands in `integrations/claude-code/hooks/hooks.json`. Bump that pin with every release, together with
`__version__` (which `pyproject.toml` reads), `server.json` and the plugin manifests. `tests/test_manifests.py` fails if a pin or a manifest version
does not match `__version__`.

## Live tests
Only against a wallet you can throw away, and never in CI:

```sh
ZGM_MEMORY_LIVE=1 ZGM_MEMORY_LIVE_KEY=... uv run --extra dev pytest -m live   # one question
ZGM_MEMORY_KEY=... uv run python scripts/live_e2e.py all --out e2e-results    # full check, under $0.50
```

Never paste a real key, transcript or `e2e-results/` output containing private data into an issue.

## New transcript formats
Add a small, invented fixture under `tests/fixtures/`, a reader in `src/zgm_memory/transcripts.py`, and detection in
`detect_format`. Keep tool results clipped and sensitive-file output dropped.

## Style
Docs in concise British English, no em dashes, and only claims we have measured, with a link to how.

By contributing you agree that your contributions are licensed under the MIT licence.
