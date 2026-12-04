"""MCPServer app wiring: shared service, lifespan, instructions, tool registration, HTTP options."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp

from ratio_mcp.auth import SharedSecretGate, allow_path_secret, require_secret
from ratio_mcp.context import (
    AppContext,
    control_warning,
    get_service,
    require_credentials,
    token_path,
)
from ratio_mcp.errors import quiet_aioratio_logging
from ratio_mcp.service import RatioService
from ratio_mcp.session import build_session
from ratio_mcp.tools import register_tools

NAME = "ratio-mcp"


def _package_version() -> str:
    try:
        return version(NAME)
    except PackageNotFoundError:
        return "0+unknown"


def build_instructions(control_warning: str = "") -> str:
    parts = [
        "Ratio MCP connects clients to the authenticated user's Ratio EV charger(s). "
        "Reads: list_chargers, get_charger_status, list_vehicles, get_settings, "
        "get_diagnostics (redacted) and get_session_history (one page per call; pass "
        "next_token for more).",
        "Writes: start_charging and stop_charging only. Each sends one command, then polls "
        "briefly and reports confirmed, unconfirmed, refused or already_stopped. Do not repeat "
        "a write that came back unconfirmed without reading the charger status first.",
        "confirmed only means the state was observed within the poll window; it can still be "
        "changed afterwards.",
        "If there is more than one charger, pass its serial; otherwise it is resolved "
        "automatically.",
    ]
    if control_warning:
        parts.append(control_warning)
    return "\n\n".join(parts)


INSTRUCTIONS = build_instructions()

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
async def app_lifespan(server: MCPServer[AppContext]) -> AsyncIterator[AppContext]:
    """Server lifespan: stdio runs it once per process, streamable HTTP once at startup of
    the session manager. Either way the shared service is closed when it ends."""
    try:
        yield AppContext(service=_shared_service())
    finally:
        await close_shared_service()


def _build(server: MCPServer[AppContext], warning: str) -> MCPServer[AppContext]:
    register_tools(server, get_service, warning)
    return server


def create_server() -> MCPServer[AppContext]:
    """stdio server."""
    quiet_aioratio_logging()
    require_credentials()
    warning = control_warning()  # read once, at construction
    return _build(
        MCPServer(
            NAME,
            version=_package_version(),
            instructions=build_instructions(warning),
            lifespan=app_lifespan,
        ),
        warning,
    )


def create_http_server() -> MCPServer[AppContext]:
    """Streamable HTTP server (unauthenticated on its own: serve it via ``create_http_app``)."""
    return create_server()


def create_http_app() -> ASGIApp:
    """The streamable HTTP ASGI app behind the shared-secret gate.

    Raises RuntimeError if RATIO_MCP_SECRET is unset or too short.
    """
    secret = require_secret()
    allow_path = allow_path_secret()
    options = http_options()
    app = create_http_server().streamable_http_app(
        host=options["host"], transport_security=options["transport_security"]
    )
    return SharedSecretGate(app, secret, allow_path)


LOOPBACK_HOSTS = ("127.0.0.1:*", "localhost:*", "[::1]:*")


def http_options() -> dict[str, Any]:
    """Bind and DNS-rebinding settings for the streamable HTTP app.

    Binds 127.0.0.1:8000 unless RATIO_MCP_HOST / RATIO_MCP_PORT say otherwise. DNS-rebinding
    protection (Host and Origin validation) is always on; RATIO_MCP_ALLOWED_HOSTS (comma
    separated, e.g. ``ratio.example.com``) adds hosts on top of loopback for reverse proxies.
    """
    host = os.environ.get("RATIO_MCP_HOST", "").strip() or "127.0.0.1"
    port = int(os.environ.get("RATIO_MCP_PORT", "").strip() or 8000)
    extra = [
        h.strip() for h in os.environ.get("RATIO_MCP_ALLOWED_HOSTS", "").split(",") if h.strip()
    ]
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[*LOOPBACK_HOSTS, *extra],
        allowed_origins=[
            *(f"{scheme}://{h}" for h in [*LOOPBACK_HOSTS, *extra] for scheme in ("http", "https")),
        ],
    )
    return {"host": host, "port": port, "transport_security": security}
