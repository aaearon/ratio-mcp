# Build from this repo alone: docker build -t ratio-mcp .
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY src/ src/
RUN pip install --no-cache-dir .
# Containers must bind 0.0.0.0 to be reachable; set RATIO_MCP_ALLOWED_HOSTS to the Host
# header(s) clients use (requests with any other Host are rejected). RATIO_MCP_SECRET
# (>= 32 chars) is REQUIRED at runtime and deliberately not baked in: pass it with
# `-e`/env_file or an orchestrator secret.
ENV RATIO_MCP_HOST=0.0.0.0 RATIO_TOKEN_PATH=/data/ratio-tokens.json
VOLUME /data
EXPOSE 8000
CMD ["python", "-m", "ratio_mcp", "streamable-http"]
