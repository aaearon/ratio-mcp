"""Map exceptions to fixed, leak-free ToolError messages.

aioratio embeds response bodies (``_transport.py``), raw Cognito bodies
(``auth.py``) and URLs in its exception text, so ``str(exc)`` of any aioratio or
aiohttp exception is never used here.
"""

import logging
from typing import NoReturn

import aiohttp
from aioratio.exceptions import (
    RatioApiError,
    RatioAuthError,
    RatioConnectionError,
    RatioRateLimitError,
)
from mcp.server.mcpserver.exceptions import ToolError


class InvalidInput(ValueError):
    """Raised by our own input validation; its message is safe to show the client."""


RATE_LIMITED = "retry later"
AUTH_FAILED = "re-auth needed"
UNREACHABLE = "unreachable"
INTERNAL = "internal error"


def sanitise(exc: BaseException) -> ToolError:
    """Return a ToolError carrying only a fixed message for ``exc``."""
    if isinstance(exc, ToolError):
        return exc
    # RateLimit subclasses ApiError: it must be checked first.
    if isinstance(exc, RatioRateLimitError):
        return ToolError(RATE_LIMITED)
    if isinstance(exc, RatioApiError):
        return ToolError(f"HTTP {exc.status}" if exc.status is not None else "API error")
    if isinstance(exc, RatioAuthError):
        return ToolError(AUTH_FAILED)
    # HostNotAllowed (ratio_mcp.session) is an aiohttp.ClientError.
    if isinstance(exc, (RatioConnectionError, aiohttp.ClientError)):
        return ToolError(UNREACHABLE)
    if isinstance(exc, InvalidInput):
        return ToolError(str(exc))  # our own validated input messages
    # Any other ValueError (json/parsing/library) may echo upstream values: generic.
    return ToolError(INTERNAL)


def raise_sanitised(exc: BaseException) -> NoReturn:
    """Raise ``sanitise(exc)`` with the original chain suppressed."""
    raise sanitise(exc) from None


def quiet_aioratio_logging() -> None:
    """aioratio logs response bodies at DEBUG; pin its logger to INFO."""
    logging.getLogger("aioratio").setLevel(logging.INFO)
