# ratio-mcp

MCP server that lets an AI agent read and control a [Ratio](https://ratio.energy/) EV charger. It wraps [`aioratio`](https://pypi.org/project/aioratio/) (pinned exactly) and is unofficial.

Writes are limited to starting and stopping a charge session. There are no `set_*`, OCPP, firmware, vehicle add/remove or BLE tools.

## Tools

| Tool | Type | Annotations |
|------|------|-------------|
| `list_chargers` | read | readOnly, openWorld |
| `get_charger_status` | read | readOnly, openWorld |
| `list_vehicles` | read | readOnly, openWorld |
| `get_settings` | read | readOnly, openWorld |
| `get_diagnostics` | read (redacted) | readOnly, openWorld |
| `get_session_history` | read (one page per call, returns `next_token`) | readOnly, openWorld |
| `start_charging` | write | not readOnly, not destructive, not idempotent, openWorld |
| `stop_charging` | write | not readOnly, destructive, idempotent, openWorld |

`serial` is optional wherever the account has exactly one charger; with several (or none) the tool errors listing the serials.

## Write outcomes

Writes send the library command once, never retry it, then poll for up to 10 s to confirm. Result `outcome`:

- `confirmed`: the new state was observed in the window. It can still be overridden afterwards.
- `unconfirmed`: the command was sent (or may have been, after a timeout/connection error) but the change was not observed. Check `get_charger_status` before retrying.
- `already_stopped`: `stop_charging` found no active session; nothing sent.
- `refused`: `start_charging` was not allowed by the charger; nothing sent.

Note: aioratio resends a request once after a 401, so one library call can be two wire sends. Accepted: a duplicate start or stop reaches the same end state.

## Dual-control warning

If the charger is also driven by Home Assistant (the OCPP integration and the HA ratio integration), those can re-enable or disable charging right after a command. `confirmed` only means the state was seen, not that it stuck. Both write tool descriptions carry this warning.

## Security model

- Outbound host allow-list: `GuardedSession` permits only the Ratio API host and the Cognito host, https, port 443, no userinfo. Every request is checked before a socket opens.
- No redirects are ever followed (`allow_redirects` is forced off); `trust_env` is off, so proxy env vars are ignored.
- Errors are sanitised to fixed messages (`retry later`, `re-auth needed`, `unreachable`, `HTTP <status>`, `internal error`). Response bodies, tokens and URLs never reach the client. The `aioratio` logger is pinned to INFO.
- `get_diagnostics` is redacted: no SSID, IP, gateway, netmask, backend URL or controller serials.
- Known blind spots: DNS rebinding and IP-literal hosts.

## Configuration

| Variable | Purpose |
|----------|---------|
| `RATIO_EMAIL`, `RATIO_PASSWORD` | Ratio account credentials (required) |
| `RATIO_TOKEN_PATH` | Token file (kept 0600; use a persistent path in Docker) |
| `RATIO_MCP_ALLOW_PATH_SECRET` | streamable-http only, optional; `1`/`true`/`yes` enables the `/<secret>/mcp` path form, anything else (default) disables it |
| `RATIO_MCP_SECRET` | streamable-http only, required, at least 32 characters; the server refuses to start without it. Generate with `openssl rand -hex 32` |
| `RATIO_MCP_HOST` | streamable-http bind address. Default `127.0.0.1`; any other value (e.g. `0.0.0.0`) is an explicit opt-in to network exposure |
| `RATIO_MCP_PORT` | streamable-http port (default `8000`) |
| `RATIO_MCP_ALLOWED_HOSTS` | Comma-separated Host headers accepted in addition to loopback, e.g. `ratio.example.com`. Needed behind a reverse proxy or in Docker |
| `RATIO_LIVE` | `1` enables `scripts/live_verify.py` |

See `.env.example`.

## Modes

`python -m ratio_mcp [mode]`:

- `stdio` (default).
- `streamable-http`, shared-secret protected (see below). Binds `127.0.0.1` unless `RATIO_MCP_HOST` says otherwise, and DNS-rebinding protection (Host/Origin validation) is always on; use `RATIO_MCP_ALLOWED_HOSTS` for reverse-proxy hostnames.

`python -m ratio_mcp --help` prints usage.

### Shared-secret authentication (streamable-http)

Single-user model: whoever holds `RATIO_MCP_SECRET` controls the charger.

1. `openssl rand -hex 32`, set it as `RATIO_MCP_SECRET`. The secret must match `[A-Za-z0-9_-]{32,}` (it is used verbatim in a URL path); anything else is refused at startup. In a Docker `--env-file`, do not quote the value: quotes become part of the secret.
2. claude.ai custom connector: URL `https://<host>/mcp`, request header `Authorization: Bearer <secret>`, No sign-in. The header form is the default and always on.
3. ChatGPT web/mobile: use OpenAI's Secure MCP Tunnel. Run `tunnel-client` near the server, point it at the server's `/mcp`, and inject the bearer header via `mcp.extra_headers` from an env/file reference (do not inline the secret). Add the Host the tunnel uses (e.g. the compose service name) to `RATIO_MCP_ALLOWED_HOSTS`.
4. Fallback for clients that cannot send headers: set `RATIO_MCP_ALLOW_PATH_SECRET=1` (only `1`, `true` or `yes`, case-insensitive; anything else, including unset, disables it) and use `https://<host>/<secret>/mcp`. Off by default; when off, that URL gets the same bare 404 as any unknown path.

Anything else (wrong or missing secret, other paths, other auth schemes, or leading/doubled spaces in the header; the `Bearer` scheme name is case-insensitive and trailing whitespace is stripped by the HTTP parser, so it never reaches the gate) gets a bare `404 Not Found` with no `WWW-Authenticate` header, so clients do not start OAuth discovery. Compared with `hmac.compare_digest`.

Security notes:

- Serve behind an HTTPS reverse proxy only; the secret travels in clear over plain HTTP.
- If you enable the path form, it puts the secret in the URL, so it lands in reverse-proxy access logs. Disable or redact them (Traefik's access log is off by default). The server itself runs uvicorn with its access log off. Prefer the header form (the default).
- The secret is long-lived. Rotate by changing the env var, restarting, and re-adding the connectors.

Single worker only: the client, token file and cache are per process. The Docker image (`docker build -t ratio-mcp .`) sets `RATIO_MCP_HOST=0.0.0.0`; you must also set `RATIO_MCP_ALLOWED_HOSTS` to the hostname clients use.

## Local development

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q
```

`RATIO_LIVE=1 PYTHONPATH=src .venv/bin/python3 scripts/live_verify.py` runs a read-only check against a real account (prints key names and shapes only).
