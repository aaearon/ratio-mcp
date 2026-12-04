# CLAUDE.md

Guidance for contributors and coding agents. MCP server for the Ratio EV charger, wrapping `aioratio` (exact pin). User-facing docs: `README.md`.

## Commands

```bash
python3 -m venv .venv && .venv/bin/pip install -e . --group dev
.venv/bin/pytest -q
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
```

## Architecture

- `server.py`: builds the `MCPServer`, HTTP options, `create_http_app()`.
- `auth.py`: `SharedSecretGate`, pure ASGI (never `BaseHTTPMiddleware`).
- `session.py`: `GuardedSession`, the outbound host allow-list.
- `service.py`: wraps the aioratio client; write confirmation polling.
- `tools/reads.py`, `tools/writes.py`, `tools/common.py`: tool implementations.
- `errors.py`: `sanitise`, maps exceptions to fixed messages.
- `__main__.py`: CLI entry point (`stdio` or `streamable-http` via uvicorn).

## Conventions

- TDD: failing test first.
- No suppressions (`# type: ignore`, `# noqa`, skip/xfail) as a first move; fix the root cause. A suppression needs a commit message explaining why no real fix exists.
- Small conventional commits on a feature branch.
- Update README, CHANGELOG and this file in the same change that alters behaviour.
- Tool output is shaped by hand (`tools/reads.py`); never pass library objects through, so nothing sensitive leaks.
- Writes are start/stop only. `test_annotations.py` pins the exact tool-name set; adding a tool means changing that test deliberately.
- Fixture JSON keys come from the Ratio Android app's `@Serializable` wire format (the `addElement("...")` calls in the `$$serializer` classes of the decompiled app), never from aioratio's inline test dicts or domain field names. A drift test checks every fixture key is read by an aioratio model.

## Security invariants (do not weaken)

- Auth gate: `RATIO_MCP_SECRET` (`[A-Za-z0-9_-]{32,}`) is required for streamable-http; the server must refuse to start without it. Accepted as `Authorization: Bearer <secret>` on `/mcp`. The `/<secret>/mcp` path form is opt-in (`RATIO_MCP_ALLOW_PATH_SECRET`), off by default. Every other request gets a bare 404 with no `WWW-Authenticate` (no OAuth discovery). Compare with `hmac.compare_digest`.
- Host allow-list: Host/Origin validation is always on; loopback bind by default. Outbound traffic is restricted by `GuardedSession` to the Ratio API and Cognito hosts, https, no redirects, `trust_env` off.
- No secrets in logs or output: uvicorn runs with `access_log=False` and `server_header=False`. Never log or echo the secret, tokens or credentials. Never use `str(exc)` of an aioratio or aiohttp exception; route through `errors.sanitise`.
- `get_diagnostics` stays redacted (no SSID, IP, gateway, netmask, backend URL, controller serials).

## MCP SDK

`mcp` 2.x (`mcp.server.mcpserver.MCPServer`, snake_case fields such as `structured_content`, `is_error`, `read_only_hint`; in-memory client is `mcp.client.Client(server)`). The Streamable HTTP lifespan runs once at session-manager startup, so `app_lifespan` closes the shared service for both transports.

## Testing the guard

`aioresponses` patches `ClientSession._request`, so it never exercises the guard. Allow-list, redirect and no-socket tests must use a real `aiohttp.web` server on loopback (`build_session(allow_http_loopback=True, allowed_hosts=...)`). Use aioresponses only for happy-path wiring.

## Residual risk

aioratio's transport resends each request once after a 401, including the start/stop PUT. "Exactly once" therefore holds for library calls, not wire sends. Accepted (a duplicate start/stop reaches the same end state) and pinned by a test.

## Release

Bump the `aioratio` pin only to versions already released on PyPI, then re-run the full suite (including the host-literal and drift tests). Update `CHANGELOG.md` and the version in `pyproject.toml`.

## Live check

`scripts/live_verify.py` is read-only and gated on `RATIO_LIVE=1`. The token file defaults to the XDG state path (or `RATIO_TOKEN_PATH`); keep token files out of git.
