# CLAUDE.md

MCP server for the Ratio EV charger, wrapping `aioratio` (exact pin). Layout and design: `README.md`.

## Conventions

- TDD: failing test first. Run `.venv/bin/pytest -q`.
- Fixtures: JSON keys come verbatim from the APK `$$serializer.java` `addElement("...")` calls (from the decompiled Ratio Android app), never from aioratio's inline test dicts or domain field names. A drift test checks every fixture key is read by an aioratio model.
- No suppressions (`# type: ignore`, `# noqa`, skip/xfail) as a first move; fix the root cause. A suppression needs a commit message explaining why no real fix exists.
- Tool output is shaped by hand (`tools/reads.py`); never pass library objects through, so nothing sensitive leaks. Never use `str(exc)` of an aioratio or aiohttp exception: route through `errors.sanitise`.
- Writes are start/stop only. `test_annotations.py` pins the exact tool-name set; adding a tool means changing that test deliberately.

## MCP SDK

`mcp` 2.x (`mcp.server.mcpserver.MCPServer`, snake_case fields such as `structured_content`, `is_error`, `read_only_hint`; in-memory client is `mcp.client.Client(server)`). Streamable HTTP lifespan runs once at session-manager startup, so `app_lifespan` closes the shared service for both transports. HTTP options (loopback default, Host/Origin validation always on) live in `server.http_options()`. `server.create_http_app()` wraps the SDK app in `auth.SharedSecretGate` (pure ASGI, never `BaseHTTPMiddleware`); `__main__` runs it with uvicorn directly (`access_log=False`, the path carries the secret; `server_header=False`). `RATIO_MCP_SECRET` (`[A-Za-z0-9_-]{32,}`, use `openssl rand -hex 32`; a quoted `--env-file` value includes the quotes) is required for streamable-http; accepted as `Authorization: Bearer <secret>` on `/mcp` (scheme case-insensitive, one space). The `/<secret>/mcp` path form is opt-in, OFF by default: `RATIO_MCP_ALLOW_PATH_SECRET` in `1`/`true`/`yes` (case-insensitive, exact), read once in `create_http_app` and passed to the gate (path form must start with `/` and contain no `%`). Everything else, including the path form when disabled, is a bare 404. ChatGPT reaches the server via OpenAI's Secure MCP Tunnel (`tunnel-client` injects the Bearer header); add its Host to `RATIO_MCP_ALLOWED_HOSTS`. Never log or echo the secret.

## Testing the guard

`aioresponses` patches `ClientSession._request`, so it never exercises the guard. Allow-list, redirect and no-socket tests must use a real `aiohttp.web` server on loopback (`build_session(allow_http_loopback=True, allowed_hosts=...)`). Use aioresponses only for happy-path wiring.

## Residual risk

aioratio's transport resends each request once after a 401, including the start/stop PUT. "Exactly once" therefore holds for library calls, not wire sends. Accepted (duplicate start/stop gives the same end state) and pinned by a test.

## Release coupling

Bump the `aioratio` pin in `pyproject.toml` only to versions already released on PyPI, then re-run the full suite (including the host-literal and drift tests).

## Live check

`scripts/live_verify.py` is read-only and gated on `RATIO_LIVE=1`. The token file defaults to `./.ratio-tokens.json`; keep it gitignored.
