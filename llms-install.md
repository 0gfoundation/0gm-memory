# Installing 0gm-msa-memory (for AI agents such as Cline)

0gm-msa-memory is an MCP server (stdio) that gives a coding agent long-term memory in 0GM-2.0's in-model memory (0GM-CMSA).

## Requirements
- `uv` (https://docs.astral.sh/uv/), which provides `uvx`. Python 3.10 or newer is fetched by uv if needed.
- An API key from https://pc.0g.ai for a wallet used only by this project. Ask the user for it; never invent one.

## MCP settings
Add this server to the MCP settings file (for Cline: `cline_mcp_settings.json`):

```json
{
  "mcpServers": {
    "0gm-msa-memory": {
      "command": "uvx",
      "args": ["0gm-msa-memory", "serve"],
      "env": { "MSA_MEMORY_KEY": "<the user's key>" },
      "timeout": 300
    }
  }
}
```

## Check it works
Call the `memory_status` tool. It makes no network call and reports the wallet and what is buffered. Then
`ask_memory` with any question: a new wallet replies `NO RELEVANT MESSAGES`.

## Tools
- `ask_memory(query)`: dated verbatim quotes of relevant past messages. Slow (seconds to about 100 s), about $0.003 to
  $0.03 per call.
- `save_session(transcript_path)`: buffer a Claude Code or Codex JSONL transcript; it is saved once the buffer passes
  about 70K tokens. Secrets are redacted before anything is buffered or sent.
- `memory_status()`: free.
