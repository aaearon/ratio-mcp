# Build from this repo alone: docker build -t ratio-mcp .
# python:3.12.16-slim, multi-arch index digest looked up on Docker Hub (2026-12-04).
FROM python:3.12.16-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
RUN pip install --no-cache-dir .

# Unprivileged user (uid 10001) owning the token directory.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin ratio \
    && mkdir /data && chown ratio:ratio /data

# Containers must bind 0.0.0.0 to be reachable; set RATIO_MCP_ALLOWED_HOSTS to the Host
# header(s) clients use (requests with any other Host are rejected). RATIO_MCP_SECRET
# (>= 32 chars) is REQUIRED at runtime and deliberately not baked in: pass it with
# `-e`/env_file or an orchestrator secret.
ENV RATIO_MCP_HOST=0.0.0.0 \
    RATIO_TOKEN_PATH=/data/ratio-tokens.json

USER 10001:10001
VOLUME /data
EXPOSE 8000

# /healthz does not exist (404 by design, unauthenticated). Any HTTP response means the
# server is up; only connection errors/timeouts are unhealthy. No secret is involved.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os, sys, urllib.error, urllib.request\ntry:\n    urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('RATIO_MCP_PORT', '8000'), timeout=3)\nexcept urllib.error.HTTPError:\n    pass\nexcept Exception:\n    sys.exit(1)"]

CMD ["python", "-m", "ratio_mcp", "streamable-http"]
