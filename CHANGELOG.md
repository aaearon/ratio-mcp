# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.0] - Unreleased

### Added

- MCP server for the Ratio EV charger over stdio and streamable HTTP, built on `aioratio` 0.13.0.
- Read tools: `list_chargers`, `get_charger_status`, `list_vehicles`, `get_settings`, `get_diagnostics` (redacted), `get_session_history`.
- Write tools limited to `start_charging` and `stop_charging`, sent once, never retried, with confirmation polling and explicit outcomes (`confirmed`, `unconfirmed`, `already_stopped`, `refused`).
- Shared-secret authentication for streamable HTTP (`Authorization: Bearer`), with an opt-in secret-in-path form.
- Host/Origin validation, loopback bind by default, and an outbound allow-list limiting traffic to the Ratio API and Cognito.
- Sanitised errors and redacted diagnostics so tokens, URLs and response bodies never reach the client.
- Optional `RATIO_MCP_CONTROL_WARNING` to warn the assistant about other systems controlling the charger.
- Token file location follows `$XDG_STATE_HOME` (`RATIO_TOKEN_PATH` overrides).
- Dockerfile (pinned base image, non-root user, healthcheck), CI, MIT license and security policy.
