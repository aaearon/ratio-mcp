"""Server wiring: tool registration, shared service lifecycle, env handling, e2e smoke."""

import base64
import json
import os
import re
import time
from types import SimpleNamespace

import pytest
from aiohttp import ClientResponse
from aioratio import const
from aioratio.token_store import JsonFileTokenStore, TokenBundle
from aioresponses import aioresponses
from mcp.client import Client

from ratio_mcp import server as srv
from ratio_mcp.context import require_credentials
from ratio_mcp.session import GuardedSession
from tests.fixtures import load

TOOLS = {
    "list_chargers",
    "get_charger_status",
    "list_vehicles",
    "get_settings",
    "get_diagnostics",
    "get_session_history",
    "start_charging",
    "stop_charging",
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


def test_instructions_list_tools_without_owner_warning():
    for tool in TOOLS:
        assert tool in srv.INSTRUCTIONS
    assert "OCPP" not in srv.INSTRUCTIONS and "Home Assistant" not in srv.INSTRUCTIONS


async def test_default_server_has_no_owner_warning(monkeypatch):
    monkeypatch.delenv("RATIO_MCP_CONTROL_WARNING", raising=False)
    server = srv.create_server()
    assert "Home Assistant" not in server.instructions and "OCPP" not in server.instructions
    for t in await server.list_tools():
        assert "Home Assistant" not in t.description and "OCPP" not in t.description


async def test_control_warning_env_reaches_instructions_and_write_tools(monkeypatch):
    monkeypatch.setenv("RATIO_MCP_CONTROL_WARNING", "  Solar optimiser may override.  ")
    server = srv.create_server()
    assert server.instructions.endswith("Solar optimiser may override.")
    descs = {t.name: t.description for t in await server.list_tools()}
    for name in ("start_charging", "stop_charging"):
        assert "Solar optimiser may override." in descs[name]
    assert "Solar optimiser" not in descs["get_settings"]


async def test_blank_control_warning_is_ignored(monkeypatch):
    monkeypatch.setenv("RATIO_MCP_CONTROL_WARNING", "   ")
    assert "Warning" not in srv.create_server().instructions


async def test_service_is_shared_and_uses_guarded_session():
    first = srv._shared_service()
    assert srv._shared_service() is first
    assert isinstance(first.session, GuardedSession)
    assert first.client._session is first.session


async def test_token_path_is_honoured(tmp_path):
    service = srv._shared_service()
    assert str(service.client._token_store._path) == str(tmp_path / "tokens.json")


async def test_token_path_defaults_to_xdg_state(monkeypatch, tmp_path):
    monkeypatch.delenv("RATIO_TOKEN_PATH")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    from ratio_mcp.context import token_path

    path = token_path()
    assert path == str(tmp_path / "state" / "ratio-mcp" / "tokens.json")
    parent = tmp_path / "state" / "ratio-mcp"
    assert parent.is_dir() and (parent.stat().st_mode & 0o777) == 0o700


async def test_token_path_defaults_to_home_local_state(monkeypatch, tmp_path):
    monkeypatch.delenv("RATIO_TOKEN_PATH")
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    from ratio_mcp.context import token_path

    assert token_path() == str(tmp_path / ".local/state/ratio-mcp/tokens.json")
    assert ((tmp_path / ".local/state/ratio-mcp").stat().st_mode & 0o777) == 0o700


async def test_explicit_token_path_creates_nothing(monkeypatch, tmp_path):
    target = tmp_path / "nested" / "t.json"
    monkeypatch.setenv("RATIO_TOKEN_PATH", str(target))
    from ratio_mcp.context import token_path

    assert token_path() == str(target)
    assert not target.parent.exists()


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


async def test_http_app_shutdown_closes_service():
    server = srv.create_http_server()
    service = srv._shared_service()
    app = server.streamable_http_app(transport_security=srv.http_options()["transport_security"])
    async with app.router.lifespan_context(app):
        assert not service.session.closed
    assert service.session.closed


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
            access_token="at",
            id_token=_jwt("user-1"),
            refresh_token="rt",
            expires_at=time.time() + 3600,
        )
    )
    server = srv.create_server()
    url = re.compile(re.escape(const.API_BASE_URL) + r"/users/user-1/chargers/status.*")
    with aioresponses() as mocked:
        mocked.get(
            url, payload=[load("overview_idle")], repeat=True, response_class=_CompatResponse
        )
        async with Client(server) as client:
            res = await client.call_tool("list_chargers", {})
    assert not res.is_error
    assert "P00000000000001" in json.dumps(res.structured_content)
    assert SECRET_PASSWORD not in json.dumps(res.model_dump(mode="json"))
    assert os.stat(tmp_path / "tokens.json").st_mode & 0o777 == 0o600


async def test_initialize_reports_package_version():
    from importlib.metadata import version

    async with Client(srv.create_server()) as client:
        assert client.server_info is not None
        assert client.server_info.version == version("ratio-mcp")
