"""Server wiring: tool registration, shared service lifecycle, env handling, e2e smoke."""

import base64
import json
import os
import re
import time
from types import SimpleNamespace

import pytest
from aioresponses import aioresponses
from aioratio import const
from aiohttp import ClientResponse
from aioratio.token_store import JsonFileTokenStore, TokenBundle
from mcp.shared.memory import create_connected_server_and_client_session

from ratio_mcp import server as srv
from ratio_mcp.context import require_credentials
from ratio_mcp.session import GuardedSession
from tests.fixtures import load

TOOLS = {
    "list_chargers", "get_charger_status", "list_vehicles", "get_settings",
    "get_diagnostics", "get_session_history", "start_charging", "stop_charging",
}
SECRET_EMAIL = "secret.user@example.invalid"
SECRET_PASSWORD = "hunter2-very-secret"


@pytest.fixture(autouse=True)
async def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("RATIO_EMAIL", SECRET_EMAIL)
    monkeypatch.setenv("RATIO_PASSWORD", SECRET_PASSWORD)
    monkeypatch.setenv("RATIO_TOKEN_PATH", str(tmp_path / "tokens.json"))
    yield
    await srv.close_shared_service()


async def test_all_tools_registered():
    server = srv.create_server()
    assert {t.name for t in await server.list_tools()} == TOOLS


def test_instructions_warn_about_dual_control():
    assert "OCPP" in srv.INSTRUCTIONS
    for tool in TOOLS:
        assert tool in srv.INSTRUCTIONS


async def test_service_is_shared_and_uses_guarded_session():
    first = srv._shared_service()
    assert srv._shared_service() is first
    assert isinstance(first.session, GuardedSession)
    assert first.client._session is first.session


async def test_token_path_is_honoured(tmp_path):
    service = srv._shared_service()
    assert str(service.client._token_store._path) == str(tmp_path / "tokens.json")


async def test_token_path_defaults(monkeypatch):
    monkeypatch.delenv("RATIO_TOKEN_PATH")
    from ratio_mcp.context import token_path

    assert token_path() == "/data/ratio-tokens.json"


async def test_shutdown_closes_client_then_session(monkeypatch):
    service = srv._shared_service()
    order: list[str] = []
    real_client_close = service.client.close
    real_session_close = service.session.close

    async def client_close():
        order.append("client")
        await real_client_close()

    async def session_close():
        order.append("session")
        await real_session_close()

    monkeypatch.setattr(service.client, "close", client_close)
    monkeypatch.setattr(service.session, "close", session_close)
    session = service.session
    await srv.close_shared_service()
    assert order == ["client", "session"]
    assert session.closed
    assert srv._service is None


async def test_per_session_lifespan_does_not_close():
    service = srv._shared_service()
    async with srv.shared_lifespan(None) as ctx:
        assert ctx.service is service
    assert not service.session.closed


@pytest.mark.parametrize("missing", ["RATIO_EMAIL", "RATIO_PASSWORD"])
def test_missing_credentials_fail_fast_without_leaking(monkeypatch, missing):
    monkeypatch.delenv(missing)
    with pytest.raises(RuntimeError) as exc:
        require_credentials()
    msg = str(exc.value)
    assert missing in msg
    assert SECRET_EMAIL not in msg and SECRET_PASSWORD not in msg


def test_blank_credentials_fail(monkeypatch):
    monkeypatch.setenv("RATIO_PASSWORD", "   ")
    with pytest.raises(RuntimeError, match="RATIO_PASSWORD"):
        require_credentials()


def test_create_server_fails_fast_without_credentials(monkeypatch):
    monkeypatch.delenv("RATIO_EMAIL")
    with pytest.raises(RuntimeError, match="RATIO_EMAIL"):
        srv.create_server()


async def test_create_remote_server_builds(monkeypatch, tmp_path):
    monkeypatch.setenv("MCP_ISSUER_URL", "https://ratio.example.invalid")
    monkeypatch.setenv("MCP_AUTH_PASSWORD", "x" * 32)
    monkeypatch.setenv("OAUTH_DB_PATH", str(tmp_path / "oauth.db"))
    monkeypatch.setenv("MCP_ALLOWED_REDIRECT_HOSTS", "claude.ai,claude.com")
    server = srv.create_remote_server()
    assert {t.name for t in await server.list_tools()} == TOOLS
    assert server._mcp_server.instructions == srv.INSTRUCTIONS
    assert server.streamable_http_app() is not None


async def test_remote_app_shutdown_closes_service_and_provider(monkeypatch, tmp_path):
    monkeypatch.setenv("MCP_ISSUER_URL", "https://ratio.example.invalid")
    monkeypatch.setenv("MCP_AUTH_PASSWORD", "x" * 32)
    monkeypatch.setenv("OAUTH_DB_PATH", str(tmp_path / "oauth.db"))
    server = srv.create_remote_server()
    service = srv._shared_service()
    closed = []
    provider = server._auth_server_provider

    async def provider_close():
        closed.append("provider")

    monkeypatch.setattr(provider, "close", provider_close)
    app = server.streamable_http_app()
    async with app.router.lifespan_context(app):
        assert not service.session.closed
    assert service.session.closed
    assert closed == ["provider"]


class _CompatResponse(ClientResponse):
    """aioresponses 0.7.9 predates aiohttp 3.14's required ``stream_writer`` kwarg."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("stream_writer", SimpleNamespace(output_size=0))
        super().__init__(*args, **kwargs)


def _jwt(sub: str) -> str:
    def enc(obj: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{enc({'alg': 'none'})}.{enc({'sub': sub})}.sig"


async def test_end_to_end_smoke_with_preseeded_tokens(tmp_path):
    """Cognito SRP is not driven by aioresponses; a valid unexpired bundle is pre-seeded
    so the tool -> service -> client -> mocked API path is exercised without login."""
    store = JsonFileTokenStore(str(tmp_path / "tokens.json"))
    await store.save(
        TokenBundle(
            access_token="at", id_token=_jwt("user-1"), refresh_token="rt",
            expires_at=time.time() + 3600,
        )
    )
    server = srv.create_server()
    url = re.compile(re.escape(const.API_BASE_URL) + r"/users/user-1/chargers/status.*")
    with aioresponses() as mocked:
        mocked.get(url, payload=[load("overview_idle")], repeat=True,
                       response_class=_CompatResponse)
        async with create_connected_server_and_client_session(server._mcp_server) as client:
            res = await client.call_tool("list_chargers", {})
    assert not res.isError
    assert "P00000000000001" in json.dumps(res.structuredContent)
    assert SECRET_PASSWORD not in json.dumps(res.model_dump(mode="json"))
    assert os.stat(tmp_path / "tokens.json").st_mode & 0o777 == 0o600
