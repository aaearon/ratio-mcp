# Build context is the parent directory: docker build -f ratio-mcp/Dockerfile ..
FROM python:3.12-slim
WORKDIR /app
COPY mcp-oauth/ /app/mcp-oauth/
RUN pip install --no-cache-dir /app/mcp-oauth/
COPY ratio-mcp/pyproject.toml ratio-mcp/
COPY ratio-mcp/src/ ratio-mcp/src/
RUN pip install --no-cache-dir "./ratio-mcp[remote]"
ENV OAUTH_DB_PATH=/data/oauth.db RATIO_TOKEN_PATH=/data/ratio-tokens.json
VOLUME /data
EXPOSE 8000
CMD ["python", "-m", "ratio_mcp", "streamable-http+oauth"]
