FROM python:3.12-slim

LABEL io.modelcontextprotocol.server.name="io.github.bergvictor/ai-search-geo-mcp-server" \
      org.opencontainers.image.source="https://github.com/bergvictor/ai-search-geo-mcp-server"

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

COPY pyproject.toml README.md LICENSE ./
COPY src ./src

RUN pip install --no-cache-dir .

ENTRYPOINT ["ai-search-geo-mcp"]
