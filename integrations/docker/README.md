# Docker

```sh
docker build -t 0gm-memory .
docker run -i --rm -e ZGM_MEMORY_KEY -v 0gm-memory:/data 0gm-memory
```

As an MCP server entry:

```json
{
  "mcpServers": {
    "0gm-memory": {
      "command": "docker",
      "args": ["run", "-i", "--rm", "-e", "ZGM_MEMORY_KEY", "-v", "0gm-memory:/data", "0gm-memory"],
      "env": { "ZGM_MEMORY_KEY": "<key>" }
    }
  }
}
```

- Keep the `/data` volume: it holds the local buffer. Without it, sessions buffered but not yet saved are lost when
  the container exits.
- `save_session` reads transcript files, so mount the folder that holds them (for example
  `-v ~/.claude/projects:/transcripts:ro`) and pass paths inside the container. For automatic saving, the hooks of a
  local install are simpler.
- [`server.yaml`](server.yaml) and [`tools.json`](tools.json) are drafts for the Docker MCP catalog
  (github.com/docker/mcp-registry). The catalog builds the image from the `Dockerfile` at the repository root.

## Recommended project rule

Add the line from the main README's [Recommended project rule](../../README.md#recommended-project-rule) to this project's agent instructions (`CLAUDE.md` or `AGENTS.md`) so the agent checks
memory before changing configuration, dependencies or an earlier decision.
