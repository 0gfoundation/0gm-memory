# Cline

## Install
Add to `cline_mcp_settings.json` (Cline, MCP Servers, Configure):

```json
{
  "mcpServers": {
    "0gm-memory": {
      "command": "uvx",
      "args": ["0gm-memory", "serve"],
      "env": { "ZGM_MEMORY_KEY": "<key from pc.0g.ai>" },
      "timeout": 300
    }
  }
}
```

Cline can also install it from the repository: point it at this repo and it follows
[`llms-install.md`](../../llms-install.md).

## Marketplace submission (draft)
The Cline MCP Marketplace (github.com/cline/mcp-marketplace) takes submissions as a GitHub issue using its
"MCP Server Submission" template, not as a file in the repository. The draft answers are in
[`submission.md`](submission.md). It needs a 400 x 400 PNG logo, which this repository does not have yet.

## Recommended project rule

Add the line from the main README's [Recommended project rule](../../README.md#recommended-project-rule) to this project's `.clinerules` so the agent checks
memory before changing configuration, dependencies or an earlier decision.
