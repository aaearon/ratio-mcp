"""Per-server state and environment handling (kept separate to avoid import cycles)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Context

from ratio_mcp.service import RatioService


@dataclass
class AppContext:
    service: RatioService


def require_credentials() -> tuple[str, str]:
    """Return (RATIO_EMAIL, RATIO_PASSWORD) or fail fast. Values are never echoed."""
    values = {}
    for name in ("RATIO_EMAIL", "RATIO_PASSWORD"):
        value = os.environ.get(name, "").strip()
        if not value:
            raise RuntimeError(f"{name} is not set. Export it or put it in .env (.env.example).")
        values[name] = value
    return values["RATIO_EMAIL"], values["RATIO_PASSWORD"]


def token_path() -> str:
    """RATIO_TOKEN_PATH, else ``$XDG_STATE_HOME/ratio-mcp/tokens.json`` (default
    ``~/.local/state``), creating the default parent directory with mode 0700."""
    explicit = os.environ.get("RATIO_TOKEN_PATH", "").strip()
    if explicit:
        return explicit
    base = os.environ.get("XDG_STATE_HOME", "").strip() or str(Path.home() / ".local" / "state")
    directory = Path(base) / "ratio-mcp"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return str(directory / "tokens.json")


def control_warning() -> str:
    """Optional operator text from RATIO_MCP_CONTROL_WARNING (empty when unset or blank)."""
    return os.environ.get("RATIO_MCP_CONTROL_WARNING", "").strip()


def get_service(ctx: Context[AppContext, Any]) -> RatioService:
    """The shared RatioService for this request."""
    return ctx.request_context.lifespan_context.service
