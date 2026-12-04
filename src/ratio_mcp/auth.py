"""Shared-secret gate for streamable HTTP (pure ASGI, streaming-safe).

Accepts ``Authorization: Bearer <secret>`` on ``/mcp``. The secret as the first path segment
(``/<secret>/mcp``, rewritten to ``/mcp``) is accepted only when explicitly enabled
(``RATIO_MCP_ALLOW_PATH_SECRET``); otherwise it is treated like any other path. Everything else gets a bare
404 with no ``WWW-Authenticate``. The secret is never logged or echoed.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re

from starlette.types import ASGIApp, Receive, Scope, Send

MIN_SECRET_LENGTH = 32
MCP_PATH = "/mcp"
_SECRET_RE = re.compile(rf"[A-Za-z0-9_-]{{{MIN_SECRET_LENGTH},}}")
_BEARER_PREFIX = b"bearer "


def require_secret() -> str:
    """Return RATIO_MCP_SECRET or raise; the message never contains the value."""
    secret = os.environ.get("RATIO_MCP_SECRET", "").strip()
    if not _SECRET_RE.fullmatch(secret):
        raise RuntimeError(
            f"RATIO_MCP_SECRET must be set to at least {MIN_SECRET_LENGTH} characters "
            "of [A-Za-z0-9_-] for streamable-http (generate one with: openssl rand -hex 32)"
        )
    return secret


def allow_path_secret() -> bool:
    """True only if RATIO_MCP_ALLOW_PATH_SECRET is exactly 1/true/yes (case-insensitive)."""
    return os.environ.get("RATIO_MCP_ALLOW_PATH_SECRET", "").lower() in ("1", "true", "yes")


def _digest(value: bytes) -> bytes:
    # Fixed-length digests so the comparison does not depend on the candidate's length.
    return hashlib.sha256(value).digest()


class SharedSecretGate:
    def __init__(self, app: ASGIApp, secret: str, allow_path_secret: bool = False) -> None:
        self._app = app
        self._allow_path = allow_path_secret
        self._secret = _digest(secret.encode())
        self._bearer = self._secret

    def _matches(self, expected: bytes, candidate: bytes) -> bool:
        return hmac.compare_digest(expected, _digest(candidate))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._app(scope, receive, send)
            return
        if scope["type"] == "http":
            inner = self._authorise(scope)
            if inner is not None:
                await self._app(inner, receive, send)
                return
            await _not_found(send)
            return
        if scope["type"] == "websocket":
            await receive()
            await send({"type": "websocket.close", "code": 1008})

    def _authorise(self, scope: Scope) -> Scope | None:
        path: str = scope["path"]
        if path == MCP_PATH:
            header = b""
            for name, value in scope["headers"]:
                if name == b"authorization":
                    header = value
                    break
            # RFC 7235: scheme is case-insensitive; exactly one space before the token.
            has_scheme = header[: len(_BEARER_PREFIX)].lower() == _BEARER_PREFIX
            token = header[len(_BEARER_PREFIX) :] if has_scheme else b""
            ok = self._matches(self._bearer, token)
            return scope if ok and has_scheme else None
        if not self._allow_path:
            return None
        _, _, rest = path.partition("/")
        segment, _, tail = rest.partition("/")
        # Always compare, so timing does not reveal whether the shape matched.
        ok = self._matches(self._secret, segment.encode())
        raw: bytes = scope.get("raw_path") or b""
        if ok and path.startswith("/") and tail == MCP_PATH[1:] and b"%" not in raw.split(b"?")[0]:
            return {**scope, "path": MCP_PATH, "raw_path": MCP_PATH.encode()}
        return None


async def _not_found(send: Send) -> None:
    body = b"Not Found"
    await send(
        {
            "type": "http.response.start",
            "status": 404,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
