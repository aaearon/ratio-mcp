"""FastMCP app wiring: shared service, lifespan, instructions, tool registration, OAuth."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from mcp.server.fastmcp import FastMCP

from ratio_mcp.context import AppContext, get_service, require_credentials, token_path
from ratio_mcp.errors import quiet_aioratio_logging
from ratio_mcp.service import RatioService
from ratio_mcp.session import build_session
from ratio_mcp.tools import register_tools

NAME = "ratio-mcp"

INSTRUCTIONS = "\n\n".join(
    [
        "Ratio MCP connects clients to the authenticated user's Ratio EV charger(s). "
        "Reads: list_chargers, get_charger_status, list_vehicles, get_settings, "
        "get_diagnostics (redacted) and get_session_history (one page per call; pass "
        "next_token for more).",
        "Writes: start_charging and stop_charging only. Each sends one command, then polls "
        "briefly and reports confirmed, unconfirmed, refused or already_stopped. Do not repeat "
        "a write that came back unconfirmed without reading the charger status first.",
        "Warning: the charger may also be controlled by Home Assistant (the OCPP integration "
        "and the ratio integration). Automations there can override a start or stop after the "
        "fact, so confirmed only means the state was observed within the poll window.",
        "If there is more than one charger, pass its serial; otherwise it is resolved "
        "automatically.",
    ]
)

_service: RatioService | None = None  # one per process: shared token state and cache


def _shared_service() -> RatioService:
    """Lazily create the single RatioService; always over a GuardedSession."""
    global _service
    if _service is None:
        email, password = require_credentials()
        _service = RatioService.create(
            email=email, password=password, token_path=token_path(), session=build_session()
        )
    return _service


async def close_shared_service() -> None:
    """Close the client, then the session (aioratio does not close a supplied session)."""
    global _service
    service, _service = _service, None
    if service is None:
        return
    try:
        await service.client.close()
    finally:
        if service.session is not None:
            await service.session.close()


@asynccontextmanager
async def shared_lifespan(server: FastMCP):
    """Per-session lifespan: hands out the shared service and leaves it open."""
    yield AppContext(service=_shared_service())


@asynccontextmanager
async def app_lifespan(server: FastMCP):
    """stdio lifespan: one session per process, so close the service when it ends."""
    try:
        yield AppContext(service=_shared_service())
    finally:
        await close_shared_service()


def _build(server: FastMCP) -> FastMCP:
    register_tools(server, get_service)
    return server


def create_server() -> FastMCP:
    """stdio server."""
    quiet_aioratio_logging()
    require_credentials()
    return _build(FastMCP(NAME, instructions=INSTRUCTIONS, lifespan=app_lifespan))


def _close_on_shutdown(server: FastMCP) -> None:
    """Close the shared service and the OAuth provider when the HTTP app shuts down."""
    build = server.streamable_http_app

    def streamable_http_app():
        app = build()
        inner = app.router.lifespan_context

        @asynccontextmanager
        async def lifespan(application):
            try:
                async with inner(application):
                    yield
            finally:
                try:
                    await close_shared_service()
                finally:
                    provider = getattr(server, "_auth_server_provider", None)
                    if hasattr(provider, "close"):
                        await provider.close()

        app.router.lifespan_context = lifespan
        return app

    server.streamable_http_app = streamable_http_app


def create_http_server() -> FastMCP:
    """Plain streamable HTTP (no auth; for use behind a trusted proxy)."""
    quiet_aioratio_logging()
    require_credentials()
    server = _build(FastMCP(NAME, instructions=INSTRUCTIONS, lifespan=shared_lifespan,
                            host="0.0.0.0", port=8000))
    _close_on_shutdown(server)
    return server


def create_remote_server() -> FastMCP:
    """Streamable HTTP with OAuth via mcp-oauth.

    mcp-oauth itself reads MCP_AUTH_PASSWORD, OAUTH_DB_PATH and MCP_ALLOWED_REDIRECT_HOSTS.
    """
    from mcp_oauth import create_oauth_server

    quiet_aioratio_logging()
    require_credentials()
    server = create_oauth_server(
        "Ratio",
        shared_lifespan,
        issuer_url=os.environ["MCP_ISSUER_URL"],
        title="Ratio MCP Authorization",
    )
    server._mcp_server.instructions = INSTRUCTIONS
    _build(server)
    _close_on_shutdown(server)
    return server
