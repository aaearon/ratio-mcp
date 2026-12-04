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
| `MCP_AUTH_PASSWORD` | Password for the OAuth login page (remote mode) |
| `MCP_ISSUER_URL` | Public base URL of the server (remote mode) |
| `OAUTH_DB_PATH` | SQLite path for OAuth state (remote mode) |
| `MCP_ALLOWED_REDIRECT_HOSTS` | OAuth client redirect allow-list, e.g. `claude.ai,claude.com`. Unrelated to the outbound allow-list, which is hard-coded |
| `RATIO_LIVE` | `1` enables `scripts/live_verify.py` |

See `.env.example`.

## Modes

`python -m ratio_mcp [mode]`: `stdio` (default), `streamable-http` (no auth, local only), `streamable-http+oauth` (served at `/mcp`, needs the `remote` extra). Single worker only: the client, token file and cache are per process.

## Local development

```bash
python3 -m venv .venv
.venv/bin/pip install -e ../mcp-oauth -e ".[remote,dev]"
.venv/bin/pytest -q
```

`RATIO_LIVE=1 PYTHONPATH=src .venv/bin/python3 scripts/live_verify.py` runs a read-only check against a real account (prints key names and shapes only).
