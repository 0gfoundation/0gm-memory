# MCP server over stdio, for the Docker MCP catalog and other container hosts.
# docker build -t 0gm-msa-memory .
# docker run -i --rm -e MSA_MEMORY_KEY -v msa-memory:/data 0gm-msa-memory
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MSA_MEMORY_HOME=/data

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install . && useradd --create-home --uid 10001 app && mkdir -p /data && chown app /data

USER app
VOLUME ["/data"]
ENTRYPOINT ["0gm-msa-memory", "serve"]
