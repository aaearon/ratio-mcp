"""Shared-secret gate for streamable HTTP: path or Bearer header, bare 404 otherwise."""

import logging
import subprocess
import sys

import pytest
from starlette.testclient import TestClient

from ratio_mcp import server as srv
from ratio_mcp.auth import require_secret

SECRET = "a1b2c3d4" * 8
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "0"},
    },
}
HEADERS = {"content-type": "application/json", "accept": "application/json, text/event-stream"}


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("RATIO_EMAIL", "u@example.invalid")
    monkeypatch.setenv("RATIO_PASSWORD", "pw")
    monkeypatch.setenv("RATIO_TOKEN_PATH", str(tmp_path / "tokens.json"))
    monkeypatch.setenv("RATIO_MCP_SECRET", SECRET)
    for name in (
        "RATIO_MCP_HOST",
        "RATIO_MCP_PORT",
        "RATIO_MCP_ALLOWED_HOSTS",
        "RATIO_MCP_ALLOW_PATH_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def client():
    with TestClient(srv.create_http_app(), base_url="http://127.0.0.1:8000") as c:
        yield c


@pytest.fixture
def path_client(monkeypatch):
    monkeypatch.setenv("RATIO_MCP_ALLOW_PATH_SECRET", "1")
    with TestClient(srv.create_http_app(), base_url="http://127.0.0.1:8000") as c:
        yield c


def _post(client, path, **headers):
    return client.post(path, json=INIT, headers={**HEADERS, **headers})


def test_path_secret_reaches_mcp(path_client):
    res = _post(path_client, f"/{SECRET}/mcp")
    assert res.status_code == 200
    assert '"name":"ratio-mcp"' in res.text


def test_path_secret_keeps_query_string(path_client):
    assert _post(path_client, f"/{SECRET}/mcp?x=1").status_code == 200


def test_bearer_header_reaches_mcp(client):
    assert _post(client, "/mcp", authorization=f"Bearer {SECRET}").status_code == 200


@pytest.mark.parametrize(
    "path,headers",
    [
        ("/mcp", {}),
        ("/mcp", {"authorization": "Bearer wrong" + "x" * 30}),
        ("/mcp", {"authorization": "Bearer short"}),
        ("/mcp", {"authorization": f"Bearer  {SECRET}"}),
        ("/mcp", {"authorization": f"Bearer {SECRET} "}),
        ("/mcp", {"authorization": f"Basic {SECRET}"}),
        ("/mcp", {"authorization": SECRET}),
        ("/" + "0" * 64 + "/mcp", {}),
        ("/short/mcp", {}),
        (f"/{SECRET}", {}),
        (f"/{SECRET}/", {}),
        (f"/{SECRET}/mcp/extra", {}),
        (f"/{SECRET}/other", {}),
        (f"/x/{SECRET}/mcp", {}),
        ("/", {}),
        ("/health", {}),
        ("/.well-known/oauth-authorization-server", {}),
        ("/register", {}),
        (f"/{SECRET}/.well-known/oauth-protected-resource", {}),
    ],
)
def test_rejections_are_bare_404(client, path, headers):
    res = _post(client, path, **headers)
    assert res.status_code == 404
    assert res.text == "Not Found"
    assert "www-authenticate" not in res.headers
    assert SECRET not in res.text


def test_bearer_not_honoured_on_other_paths(client):
    res = _post(client, "/other", authorization=f"Bearer {SECRET}")
    assert res.status_code == 404


def test_foreign_host_rejected_even_with_valid_secret(path_client):
    res = _post(path_client, f"/{SECRET}/mcp", host="evil.example")
    assert res.status_code == 421
    res = _post(path_client, "/mcp", authorization=f"Bearer {SECRET}", host="evil.example")
    assert res.status_code == 421


def test_foreign_origin_rejected_even_with_valid_secret(path_client):
    res = _post(path_client, f"/{SECRET}/mcp", origin="https://evil.example")
    assert res.status_code == 403


def test_lifespan_still_closes_service():
    with TestClient(srv.create_http_app(), base_url="http://127.0.0.1:8000"):
        service = srv._service
        assert service is not None and not service.session.closed
    assert service.session.closed


def test_secret_never_logged(caplog, monkeypatch):
    monkeypatch.setenv("RATIO_MCP_ALLOW_PATH_SECRET", "1")
    caplog.set_level(logging.DEBUG)
    with TestClient(srv.create_http_app(), base_url="http://127.0.0.1:8000") as c:
        _post(c, f"/{SECRET}/mcp")
        _post(c, "/mcp", authorization="Bearer nope")
        _post(c, f"/{SECRET}x/mcp")
    # The test client's own request log (httpx) is not the server's.
    server_side = [r.getMessage() for r in caplog.records if not r.name.startswith("httpx")]
    assert SECRET not in "\n".join(server_side)


@pytest.mark.parametrize("value", [None, "", "   ", "x" * 31])
def test_require_secret_refuses_missing_or_short(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("RATIO_MCP_SECRET")
    else:
        monkeypatch.setenv("RATIO_MCP_SECRET", value)
    with pytest.raises(RuntimeError, match="RATIO_MCP_SECRET") as exc:
        require_secret()
    if value and value.strip():
        assert value not in str(exc.value)


def test_require_secret_accepts_32(monkeypatch):
    monkeypatch.setenv("RATIO_MCP_SECRET", "y" * 32)
    assert require_secret() == "y" * 32


def test_create_http_app_refuses_short_secret(monkeypatch):
    monkeypatch.setenv("RATIO_MCP_SECRET", "z" * 10)
    with pytest.raises(RuntimeError, match="RATIO_MCP_SECRET"):
        srv.create_http_app()


def _run_main(*args, secret=None):
    import os

    env = {**os.environ, "RATIO_EMAIL": "u@example.invalid", "RATIO_PASSWORD": "pw"}
    env.pop("RATIO_MCP_SECRET", None)
    if secret is not None:
        env["RATIO_MCP_SECRET"] = secret
    return subprocess.run(
        [sys.executable, "-m", "ratio_mcp", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_main_refuses_to_start_without_secret():
    res = _run_main("streamable-http")
    assert res.returncode != 0
    assert "RATIO_MCP_SECRET" in res.stderr


def test_main_refuses_short_secret_without_printing_it():
    res = _run_main("streamable-http", secret="shortsecret123")
    assert res.returncode != 0
    assert "shortsecret123" not in res.stdout + res.stderr


def test_main_help_prints_usage():
    res = _run_main("--help")
    assert res.returncode == 0
    assert "streamable-http" in res.stdout


@pytest.mark.parametrize(
    "bad",
    [
        "a/" + "b" * 31,
        "a?" + "b" * 31,
        "a#" + "b" * 31,
        "a%" + "b" * 31,
        'a"' + "b" * 31,
        "a'" + "b" * 31,
        "a " + "b" * 31,
    ],
)
def test_require_secret_refuses_unsafe_charset(monkeypatch, bad):
    monkeypatch.setenv("RATIO_MCP_SECRET", bad)
    with pytest.raises(RuntimeError, match="RATIO_MCP_SECRET") as exc:
        require_secret()
    assert bad not in str(exc.value)


def test_require_secret_accepts_hex64(monkeypatch):
    monkeypatch.setenv("RATIO_MCP_SECRET", "0f" * 32)
    assert require_secret() == "0f" * 32


async def _drive(scope, messages=()):
    from ratio_mcp.auth import SharedSecretGate

    reached = []
    sent = []
    queue = list(messages)

    async def app(s, r, snd):
        reached.append(s)

    async def receive():
        return queue.pop(0) if queue else {"type": "websocket.disconnect"}

    async def send(m):
        sent.append(m)

    await SharedSecretGate(app, SECRET, allow_path_secret=True)(scope, receive, send)
    return reached, sent


def _http_scope(path, raw_path=None, headers=()):
    return {
        "type": "http",
        "method": "POST",
        "path": path,
        "raw_path": (raw_path or path).encode(),
        "headers": list(headers),
    }


@pytest.mark.anyio
async def test_path_must_start_with_slash():
    reached, sent = await _drive(_http_scope(f"x/{SECRET}/mcp"))
    assert not reached and sent[0]["status"] == 404


@pytest.mark.anyio
async def test_encoded_slash_variant_rejected():
    scope = _http_scope(f"/{SECRET}/mcp", raw_path=f"/{SECRET}%2Fmcp")
    reached, sent = await _drive(scope)
    assert not reached and sent[0]["status"] == 404


@pytest.mark.anyio
async def test_websocket_closed_without_reaching_app():
    reached, sent = await _drive(
        {"type": "websocket", "path": f"/{SECRET}/mcp", "headers": []},
        [{"type": "websocket.connect"}],
    )
    assert not reached
    assert sent == [{"type": "websocket.close", "code": 1008}]


@pytest.mark.parametrize("scheme", ["bearer", "BEARER", "BeArEr"])
def test_bearer_scheme_case_insensitive(client, scheme):
    assert _post(client, "/mcp", authorization=f"{scheme} {SECRET}").status_code == 200


@pytest.mark.parametrize("value", [f" Bearer {SECRET}", f"Bearer\t{SECRET}", f"Bearer{SECRET}"])
def test_bearer_malformed_rejected(client, value):
    assert _post(client, "/mcp", authorization=value).status_code == 404


def test_path_session_id_not_replayable_on_mcp_without_secret(path_client):
    client = path_client
    res = _post(client, f"/{SECRET}/mcp")
    sid = res.headers["mcp-session-id"]
    again = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
        headers={**HEADERS, "mcp-session-id": sid},
    )
    assert again.status_code == 404


def test_duplicate_authorization_headers_correct_second_rejected(client):
    res = client.post(
        "/mcp",
        json=INIT,
        headers=[
            *HEADERS.items(),
            ("authorization", "Bearer " + "w" * 40),
            ("authorization", f"Bearer {SECRET}"),
        ],
    )
    assert res.status_code == 404


def test_percent_encoded_mcp_without_auth_404(client):
    assert _post(client, "/%6dcp").status_code == 404


@pytest.mark.parametrize("method", ["GET", "DELETE", "OPTIONS"])
def test_other_methods_without_auth_404(client, method):
    res = client.request(method, "/mcp", headers=HEADERS)
    assert res.status_code == 404 and res.text == "Not Found"


def test_main_disables_server_header(monkeypatch):
    import uvicorn

    from ratio_mcp import __main__ as entry

    seen = {}
    monkeypatch.setenv("RATIO_MCP_SECRET", SECRET)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    assert entry.main(["streamable-http"]) == 0
    assert seen["server_header"] is False
    assert seen["access_log"] is False


def test_path_secret_disabled_by_default(client):
    res = _post(client, f"/{SECRET}/mcp")
    assert res.status_code == 404 and res.text == "Not Found"
    assert "www-authenticate" not in res.headers


def test_bearer_still_works_by_default(client):
    assert _post(client, "/mcp", authorization=f"Bearer {SECRET}").status_code == 200


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "Yes", "yes"])
def test_path_secret_enabled_by_flag(monkeypatch, value):
    monkeypatch.setenv("RATIO_MCP_ALLOW_PATH_SECRET", value)
    with TestClient(srv.create_http_app(), base_url="http://127.0.0.1:8000") as c:
        assert _post(c, f"/{SECRET}/mcp").status_code == 200
        assert _post(c, "/mcp", authorization=f"Bearer {SECRET}").status_code == 200


@pytest.mark.parametrize("value", ["on", "2", "0", "false", "", " ", "y", "truee"])
def test_path_secret_invalid_flag_disables(monkeypatch, value):
    monkeypatch.setenv("RATIO_MCP_ALLOW_PATH_SECRET", value)
    with TestClient(srv.create_http_app(), base_url="http://127.0.0.1:8000") as c:
        assert _post(c, f"/{SECRET}/mcp").status_code == 404
