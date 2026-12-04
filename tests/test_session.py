"""Outbound guard: host allow-list, redirect refusal, proxy isolation (real local server)."""

import base64
import json
import time

import aiohttp
import aioratio.auth as aioratio_auth
import pytest
from aiohttp import web
from aioratio import const
from aioratio.auth import CognitoSrpAuth
from aioratio.client import RatioClient
from aioratio.exceptions import RatioConnectionError
from aioratio.token_store import MemoryTokenStore, TokenBundle

from ratio_mcp import session as session_mod
from ratio_mcp.session import ALLOWED_HOSTS, HostNotAllowed, build_session, check_url

API_HOST = "8q4y72fwo3.execute-api.eu-west-1.amazonaws.com"
COGNITO_HOST = "cognito-idp.eu-west-1.amazonaws.com"


# --- pure URL guard ---------------------------------------------------------
def test_allowed_hosts_literals_are_pinned():
    assert ALLOWED_HOSTS == frozenset({API_HOST, COGNITO_HOST})


def test_allowed_hosts_derive_from_aioratio_const():
    assert const.API_BASE_URL.startswith(f"https://{API_HOST}/")
    assert const.COGNITO_REGION == "eu-west-1"


@pytest.mark.parametrize(
    "url",
    [
        f"https://{API_HOST}/prod/users/x",
        f"https://{COGNITO_HOST}/",
        f"https://{API_HOST}:443/prod/x",
    ],
)
def test_check_url_accepts_allowed(url):
    check_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.com/x",
        f"https://{API_HOST}@evil.com/x",
        f"https://evil.com@{API_HOST}/x",
        f"http://{API_HOST}/x",
        f"https://{API_HOST}:8443/x",
        f"https://{API_HOST}./x",
        f"https://{API_HOST}.evil.com/x",
        f"https://{COGNITO_HOST}:99999/x",
        "https://cognito-idp.us-east-1.amazonaws.com/",
        "ftp://" + API_HOST + "/x",
        "/relative/path",
        "",
    ],
)
def test_check_url_rejects_spoofs(url):
    with pytest.raises(HostNotAllowed):
        check_url(url)


def test_host_not_allowed_is_client_error_without_url():
    assert issubclass(HostNotAllowed, aiohttp.ClientError)
    url = "https://secret-host.evil.com/token=abc"
    with pytest.raises(HostNotAllowed) as info:
        check_url(url)
    text = f"{info.value!s} {info.value!r} {info.value.args}"
    assert "secret-host" not in text and "evil.com" not in text and "token=abc" not in text


def test_loopback_http_needs_explicit_opt_in():
    with pytest.raises(HostNotAllowed):
        check_url("http://127.0.0.1:8080/x", allowed_hosts={"127.0.0.1"})
    check_url("http://127.0.0.1:8080/x", allowed_hosts={"127.0.0.1"}, allow_http_loopback=True)


def test_loopback_opt_in_does_not_open_other_hosts():
    with pytest.raises(HostNotAllowed):
        check_url("http://evil.com/x", allowed_hosts={"127.0.0.1"}, allow_http_loopback=True)
    with pytest.raises(HostNotAllowed):
        check_url(
            f"http://{API_HOST}/x", allowed_hosts={API_HOST}, allow_http_loopback=True
        )


# --- local server harness ---------------------------------------------------
class Server:
    def __init__(self):
        self.hits: list[str] = []
        self.runner: web.AppRunner | None = None
        self.base = ""

    async def _handler(self, request: web.Request) -> web.Response:
        self.hits.append(request.path)
        if request.path == "/redirect":
            return web.Response(status=302, headers={"Location": "/target"})
        if request.path == "/target":
            return web.json_response({"followed": True})
        return web.json_response({"ok": True})

    async def start(self):
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self._handler)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        host, port = self.runner.addresses[0][:2]
        self.base = f"http://{host}:{port}"

    async def stop(self):
        assert self.runner is not None
        await self.runner.cleanup()


@pytest.fixture
async def server():
    srv = Server()
    await srv.start()
    yield srv
    await srv.stop()


@pytest.fixture
async def guarded(server):
    sess = build_session(allowed_hosts={"127.0.0.1"}, allow_http_loopback=True)
    yield sess
    await sess.close()


@pytest.fixture
def connects(monkeypatch):
    """Count connection attempts made by any aiohttp connector."""
    calls: list[object] = []
    original = aiohttp.TCPConnector.connect

    async def counting(self, req, traces, timeout):
        calls.append(req.url)
        return await original(self, req, traces, timeout)

    monkeypatch.setattr(aiohttp.TCPConnector, "connect", counting)
    return calls


def _bundle() -> TokenBundle:
    seg = base64.urlsafe_b64encode(json.dumps({"sub": "u"}).encode()).rstrip(b"=").decode()
    return TokenBundle(
        access_token="ACCESS",
        id_token=f"h.{seg}.s",
        refresh_token="R",
        expires_at=time.time() + 3600,
    )


async def _client(base_url: str, sess) -> RatioClient:
    store = MemoryTokenStore()
    await store.save(_bundle())
    return RatioClient(token_store=store, session=sess, base_url=base_url)


# --- session behaviour ------------------------------------------------------
def test_build_session_ignores_environment_proxies(guarded):
    assert guarded.trust_env is False


async def test_proxy_env_vars_are_ignored(server, guarded, monkeypatch):
    for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    async with guarded.get(f"{server.base}/ok") as resp:
        assert resp.status == 200


@pytest.mark.parametrize("verb", ["request", "get", "post", "put", "patch", "delete"])
async def test_rejected_request_opens_no_connection(server, guarded, connects, verb):
    # localhost is not in the injected allow-list even though it reaches the same server.
    port = server.base.rsplit(":", 1)[1]
    url = f"http://localhost:{port}/ok"
    with pytest.raises(HostNotAllowed):
        if verb == "request":
            await guarded.request("GET", url)
        else:
            await getattr(guarded, verb)(url)
    assert connects == []
    assert server.hits == []


async def test_allowed_request_does_connect(server, guarded, connects):
    async with guarded.get(f"{server.base}/ok") as resp:
        assert resp.status == 200
    assert len(connects) == 1


@pytest.mark.parametrize("verb", ["request", "get", "post"])
async def test_redirect_never_followed_even_if_caller_asks(server, guarded, connects, verb):
    url = f"{server.base}/redirect"
    if verb == "request":
        ctx = guarded.request("GET", url, allow_redirects=True)
    elif verb == "get":
        ctx = guarded.get(url, allow_redirects=True)
    else:
        ctx = guarded.post(url, allow_redirects=True)
    async with ctx as resp:
        assert resp.status == 302
    assert server.hits == ["/redirect"]


async def test_close_and_closed(server):
    sess = build_session(allowed_hosts={"127.0.0.1"}, allow_http_loopback=True)
    assert sess.closed is False
    await sess.close()
    assert sess.closed is True


def test_no_deprecation_warning_on_build(recwarn):
    import asyncio

    async def go():
        sess = build_session()
        await sess.close()

    asyncio.run(go())
    assert not [w for w in recwarn.list if issubclass(w.category, DeprecationWarning)]


def test_production_session_rejects_loopback(recwarn):
    import asyncio

    async def go():
        sess = build_session()
        try:
            with pytest.raises(HostNotAllowed):
                await sess.get("http://127.0.0.1:1/x")
        finally:
            await sess.close()

    asyncio.run(go())


# --- through real aioratio (API path and Cognito path) ----------------------
async def test_api_path_302_not_followed(server, guarded):
    client = await _client(server.base, guarded)
    out = await client.transport.request("GET", "/redirect")
    assert out != {"followed": True}
    assert server.hits == ["/redirect"]


async def test_cognito_path_302_not_followed(server, guarded, monkeypatch):
    monkeypatch.setattr(aioratio_auth, "_cognito_url", lambda region: f"{server.base}/redirect")
    auth = CognitoSrpAuth(
        email="a@b.c",
        password="pw",
        token_store=MemoryTokenStore(),
        session=guarded,
    )
    out = await auth._cognito_call("InitiateAuth", {})
    assert out != {"followed": True}
    assert server.hits == ["/redirect"]


async def test_api_rejection_is_ratio_connection_error(server, connects):
    sess = build_session(allowed_hosts={"somewhere-else.invalid"}, allow_http_loopback=True)
    try:
        client = await _client(server.base, sess)
        with pytest.raises(RatioConnectionError) as info:
            await client.transport.request("GET", "/ok")
        assert str(info.value) == "outbound host not allowed"
    finally:
        await sess.close()
    assert connects == []
    assert server.hits == []


async def test_cognito_rejection_is_ratio_connection_error(server, monkeypatch, connects):
    monkeypatch.setattr(aioratio_auth, "_cognito_url", lambda region: f"{server.base}/ok")
    sess = build_session(allowed_hosts={"somewhere-else.invalid"}, allow_http_loopback=True)
    try:
        auth = CognitoSrpAuth(
            email="a@b.c", password="pw", token_store=MemoryTokenStore(), session=sess
        )
        with pytest.raises(RatioConnectionError) as info:
            await auth._cognito_call("InitiateAuth", {})
        assert str(info.value) == "outbound host not allowed"
    finally:
        await sess.close()
    assert connects == []
    assert server.hits == []


def test_default_allow_list_is_what_aioratio_uses():
    assert session_mod.ALLOWED_HOSTS == frozenset(
        {
            const.API_BASE_URL.split("/")[2],
            f"cognito-idp.{const.COGNITO_REGION}.amazonaws.com",
        }
    )
