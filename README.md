# ratio-mcp

An [MCP](https://modelcontextprotocol.io/) server that lets an AI assistant read the status of a [Ratio](https://ratio.energy/) EV charger and start or stop a charge session. It is built on [`aioratio`](https://pypi.org/project/aioratio/), pinned to an exact version.

> **Unofficial.** This project is not affiliated with, endorsed by, or supported by Ratio Electric. It uses the same cloud API as the Ratio mobile app, which may change without notice.
>
> **This controls real hardware.** `start_charging` and `stop_charging` act on a physical charger connected to your car and your mains supply. Review what your assistant is allowed to call, and keep the shared secret private.

Writes are limited to starting and stopping a charge session. There are no `set_*`, OCPP, firmware, vehicle add/remove or BLE tools.

## Install

```bash
pip install ratio-mcp      # or: uvx ratio-mcp
```

PyPI publication is pending; until then install from source:

```bash
pip install git+https://github.com/aaearon/ratio-mcp
```

A Docker image can be built from this repo (`docker build -t ratio-mcp .`); it runs as a non-root user and serves streamable HTTP.

Requires Python 3.11+ and a Ratio account (email and password).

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

If the charger is also driven by another system (for example Home Assistant or an OCPP backend), that system can re-enable or disable charging right after a command. `confirmed` only means the state was seen, not that it stuck. Set `RATIO_MCP_CONTROL_WARNING` to surface this to the assistant in the server instructions and the write tool descriptions.

## Security model

- Outbound host allow-list: `GuardedSession` permits only the Ratio API host and the Cognito host, https, port 443, no userinfo. Every request is checked before a socket opens.
- No redirects are ever followed (`allow_redirects` is forced off); `trust_env` is off, so proxy env vars are ignored.
- Errors are sanitised to fixed messages (`retry later`, `re-auth needed`, `unreachable`, `HTTP <status>`, `internal error`). Only our own validation messages (for example `unknown charger serial`) reach the client verbatim; every other error becomes `internal error`. Response bodies, tokens and URLs never reach the client. The `aioratio` logger is pinned to INFO.
- A serial that is not on the authenticated account is rejected with `unknown charger serial` before any URL or write lock is built.
- `get_diagnostics` is redacted: no SSID, IP, gateway, netmask, backend URL or controller serials.
- Known blind spots: DNS rebinding and IP-literal hosts.
- Whoever holds the shared secret controls the charger. There are no per-user permissions.
- Serve behind an HTTPS reverse proxy only; the secret travels in clear over plain HTTP.
- The path form puts the secret in the URL, so it lands in reverse-proxy access logs. Leave it disabled, or disable or redact those logs. The server itself runs uvicorn with its access log off.
- The secret is long-lived. Rotate it by changing `RATIO_MCP_SECRET`, restarting, and updating every client.
- Your Ratio password lives in the server's environment, and refreshed tokens are stored in `RATIO_TOKEN_PATH`. Protect both.

See `SECURITY.md` for how to report vulnerabilities.

## Configuration

All settings are environment variables.

| Variable | Purpose |
|----------|---------|
| `RATIO_EMAIL`, `RATIO_PASSWORD` | Ratio account credentials (required) |
| `RATIO_TOKEN_PATH` | Token file, kept mode 0600. Default `$XDG_STATE_HOME/ratio-mcp/tokens.json`, falling back to `~/.local/state/ratio-mcp/tokens.json`. The Docker image sets `/data/ratio-tokens.json`; mount a volume there |
| `RATIO_MCP_CONTROL_WARNING` | Optional free text appended to the server instructions and to the `start_charging` / `stop_charging` tool descriptions. Use it to warn the assistant that another system (for example Home Assistant or an OCPP backend) also controls the charger |
| `RATIO_MCP_SECRET` | streamable-http only, required, at least 32 characters matching `[A-Za-z0-9_-]`; the server refuses to start without it. Generate with `openssl rand -hex 32` |
| `RATIO_MCP_ALLOW_PATH_SECRET` | streamable-http only, optional; `1`/`true`/`yes` enables the `/<secret>/mcp` path form, anything else (default) disables it |
| `RATIO_MCP_HOST` | streamable-http bind address. Default `127.0.0.1`; any other value (e.g. `0.0.0.0`) is an explicit opt-in to network exposure |
| `RATIO_MCP_PORT` | streamable-http port (default `8000`) |
| `RATIO_MCP_ALLOWED_HOSTS` | Comma-separated Host headers accepted in addition to loopback, e.g. `ratio.example.com`. Needed behind a reverse proxy or in Docker |
| `RATIO_LIVE` | `1` enables `scripts/live_verify.py` |

See `.env.example`.

## Usage

`ratio-mcp [mode]` (or `python -m ratio_mcp [mode]`); `--help` prints usage.

- `stdio` (default): for local clients that launch the server themselves.
- `streamable-http`: remote HTTP at `/mcp`, protected by a shared secret (see below). Binds `127.0.0.1` unless `RATIO_MCP_HOST` says otherwise. DNS-rebinding protection (Host/Origin validation) is always on; use `RATIO_MCP_ALLOWED_HOSTS` for reverse-proxy hostnames.

### Claude Desktop (stdio)

`claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "ratio": {
      "command": "uvx",
      "args": ["ratio-mcp"],
      "env": {
        "RATIO_EMAIL": "you@example.com",
        "RATIO_PASSWORD": "your-ratio-password"
      }
    }
  }
}
```

If you installed with `pip`, use `"command": "ratio-mcp"` and drop `args`.

## Remote access (streamable HTTP)

Single-user model: whoever holds `RATIO_MCP_SECRET` controls the charger.

1. Generate a secret: `openssl rand -hex 32`, set it as `RATIO_MCP_SECRET`. It must match `[A-Za-z0-9_-]{32,}`; anything else is refused at startup. In a Docker `--env-file`, do not quote the value: quotes become part of the secret.
2. Run `RATIO_MCP_SECRET=... RATIO_MCP_ALLOWED_HOSTS=ratio.example.com ratio-mcp streamable-http` behind an HTTPS reverse proxy.
3. Clients send `Authorization: Bearer <secret>` to `https://<host>/mcp`.

### claude.ai custom connector

Add a custom connector with URL `https://<host>/mcp`, authentication **No sign-in**, and the request header `Authorization: Bearer <secret>`.

### Codex / ChatGPT desktop

Add a custom MCP server with URL `https://<host>/mcp` and a bearer token taken from an environment variable that holds the secret (for Codex, `bearer_token_env_var` in the server entry of `config.toml`). Do not paste the secret into a config file you commit.

### ChatGPT web and mobile (Secure MCP Tunnel)

ChatGPT cannot send custom headers to an arbitrary URL, so use OpenAI's Secure MCP Tunnel: run `tunnel-client` next to the server and let it inject the bearer header. Generic `docker-compose.yml`:

```yaml
services:
  ratio-mcp:
    build: .
    command: ["python", "-m", "ratio_mcp", "streamable-http"]
    env_file: .env          # RATIO_EMAIL, RATIO_PASSWORD, RATIO_MCP_SECRET (unquoted)
    environment:
      RATIO_MCP_ALLOWED_HOSTS: "ratio-mcp:8000"
    volumes:
      - ratio-data:/data

  tunnel:
    image: ghcr.io/openai/tunnel-client
    depends_on: [ratio-mcp]
    environment:
      MCP_SERVER_URL: http://ratio-mcp:8000/mcp
      MCP_EXTRA_HEADERS: "Authorization: file:/run/secrets/ratio_mcp_bearer"
      MCP_OAUTH_DISCOVERY: disabled
    command: ["--control-plane.api-key=file:/run/secrets/openai_tunnel_api_key"]
    secrets:
      - ratio_mcp_bearer
      - openai_tunnel_api_key

secrets:
  ratio_mcp_bearer:
    file: ./secrets/ratio_mcp_bearer      # the line: Bearer <secret>
  openai_tunnel_api_key:
    file: ./secrets/openai_tunnel_api_key

volumes:
  ratio-data:
```

Notes: the server reads its secret from the `RATIO_MCP_SECRET` environment variable (not from a file). The `ratio_mcp_bearer` file must contain the full header value `Bearer <secret>`. `tunnel-client` option names are OpenAI's and may change; check their current documentation.

### Authentication details

- Header form (default, always on): `Authorization: Bearer <secret>` on `/mcp`. The scheme name is case-insensitive; exactly one space follows it.
- Path form (opt-in): set `RATIO_MCP_ALLOW_PATH_SECRET=1` and use `https://<host>/<secret>/mcp` for clients that cannot send headers. When off, that URL gets the same bare 404 as any unknown path.
- Anything else (wrong or missing secret, other paths, other auth schemes) gets a bare `404 Not Found` with no `WWW-Authenticate` header, so clients do not start OAuth discovery. The secret is compared with `hmac.compare_digest`.

Single worker only: the client, token file and cache are per process.

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -e . --group dev      # PEP 735 dependency group; needs pip >= 25.1, or: uv pip install -e . --group dev
.venv/bin/pytest -q
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
```

`RATIO_LIVE=1 PYTHONPATH=src .venv/bin/python3 scripts/live_verify.py` runs a read-only check against a real account (prints key names and shapes only). See `CLAUDE.md` for contributor conventions.

## License

MIT, see `LICENSE`.
