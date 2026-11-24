# Docker

```sh
docker build -t 0gm-msa-memory .
docker run -i --rm -e MSA_MEMORY_KEY -v msa-memory:/data 0gm-msa-memory
```

As an MCP server entry:

```json
{
  "mcpServers": {
    "0gm-msa-memory": {
      "command": "docker",
      "args": ["run", "-i", "--rm", "-e", "MSA_MEMORY_KEY", "-v", "msa-memory:/data", "0gm-msa-memory"],
      "env": { "MSA_MEMORY_KEY": "<key>" }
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
