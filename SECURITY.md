# Security Policy

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub security advisories: <https://github.com/aaearon/ratio-mcp/security/advisories/new>. Do not open a public issue for security problems. Expect an initial response within a few days; this is a hobby project maintained on a best-effort basis.

## Scope

In scope: authentication bypass of the shared-secret gate, Host/Origin validation bypass, the outbound host allow-list, leakage of secrets, tokens, credentials or account data through logs, errors or tool output, and unintended write capability beyond start/stop.

Out of scope: vulnerabilities in the Ratio cloud, the charger firmware or `aioratio` itself (report those upstream), and issues that require the attacker to already hold the shared secret or the Ratio credentials. Known blind spots are DNS rebinding and IP-literal hosts on the outbound allow-list.

## Security model

This is a single-owner server. Whoever holds `RATIO_MCP_SECRET` (or can run the stdio process) controls the charger; there are no per-user permissions. Serve streamable HTTP only behind an HTTPS reverse proxy, keep the secret and your Ratio password out of version control, and rotate the secret if it may have leaked. See the Security model section of `README.md`.
