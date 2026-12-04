"""Outbound HTTP guard: only the Ratio API and Cognito hosts, https, never follow redirects.

Why a wrapper and not a ``ClientSession`` subclass: aiohttp warns on subclassing
(``__init_subclass__`` DeprecationWarning), and ``post()``/``get()``/... call the private
``_request`` directly, so overriding ``request()`` would miss aioratio's Cognito ``post()``.
``GuardedSession`` duck-types the methods aioratio uses (``request``, ``post``, ``close``)
and funnels every verb through one checked ``request``.

Blind spots (same level as hevy-mcp): DNS rebinding and IP-literal hosts are not covered.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import aiohttp
from aioratio import const

ALLOWED_HOSTS: frozenset[str] = frozenset(
    {
        urlsplit(const.API_BASE_URL).hostname or "",
        f"cognito-idp.{const.COGNITO_REGION}.amazonaws.com",
    }
)
_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


class HostNotAllowed(aiohttp.ClientError):
    """Raised before any connection is made. The message deliberately omits the URL."""

    def __init__(self) -> None:
        super().__init__("outbound host not allowed")


def check_url(
    url: Any,
    *,
    allowed_hosts: frozenset[str] | set[str] = ALLOWED_HOSTS,
    allow_http_loopback: bool = False,
) -> None:
    """Refuse any URL that is not https on an allowed host, default port, without userinfo.

    ``allow_http_loopback`` (tests only) additionally permits plain http, any port, but only
    for allowed hosts that are loopback addresses.
    """
    try:
        parts = urlsplit(str(url))
        port = parts.port
    except ValueError:
        raise HostNotAllowed from None
    host = parts.hostname
    if host is None or host not in allowed_hosts or "@" in parts.netloc:
        raise HostNotAllowed
    if parts.scheme == "https" and port in (None, 443):
        return
    if allow_http_loopback and parts.scheme == "http" and host in _LOOPBACK:
        return
    raise HostNotAllowed


class GuardedSession:
    """Checks every request URL and forces ``allow_redirects=False``."""

    def __init__(
        self,
        *,
        allowed_hosts: frozenset[str] | set[str] = ALLOWED_HOSTS,
        allow_http_loopback: bool = False,
    ) -> None:
        self._allowed_hosts = allowed_hosts
        self._allow_http_loopback = allow_http_loopback
        self._inner = aiohttp.ClientSession(trust_env=False)

    @property
    def trust_env(self) -> bool:
        return self._inner.trust_env

    @property
    def closed(self) -> bool:
        return self._inner.closed

    async def close(self) -> None:
        await self._inner.close()

    def request(self, method: str, url: Any, **kwargs: Any) -> Any:
        check_url(
            url,
            allowed_hosts=self._allowed_hosts,
            allow_http_loopback=self._allow_http_loopback,
        )
        kwargs["allow_redirects"] = False
        return self._inner.request(method, url, **kwargs)

    def get(self, url: Any, **kwargs: Any) -> Any:
        return self.request("GET", url, **kwargs)

    def post(self, url: Any, **kwargs: Any) -> Any:
        return self.request("POST", url, **kwargs)

    def put(self, url: Any, **kwargs: Any) -> Any:
        return self.request("PUT", url, **kwargs)

    def patch(self, url: Any, **kwargs: Any) -> Any:
        return self.request("PATCH", url, **kwargs)

    def delete(self, url: Any, **kwargs: Any) -> Any:
        return self.request("DELETE", url, **kwargs)


def build_session(
    *,
    allowed_hosts: frozenset[str] | set[str] = ALLOWED_HOSTS,
    allow_http_loopback: bool = False,
) -> GuardedSession:
    """Production call is ``build_session()``; the keyword args exist for tests."""
    return GuardedSession(allowed_hosts=allowed_hosts, allow_http_loopback=allow_http_loopback)
