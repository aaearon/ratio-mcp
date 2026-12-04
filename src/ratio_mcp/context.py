"""Per-server state and environment handling (kept separate to avoid import cycles)."""

from __future__ import annotations

import os
from dataclasses import dataclass

from mcp.server.mcpserver import Context

from ratio_mcp.service import RatioService

DEFAULT_TOKEN_PATH = "/data/ratio-tokens.json"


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
    return os.environ.get("RATIO_TOKEN_PATH", "").strip() or DEFAULT_TOKEN_PATH


def get_service(ctx: Context) -> RatioService:
    """The shared RatioService for this request."""
    return ctx.request_context.lifespan_context.service
