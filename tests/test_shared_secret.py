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
    for name in ("RATIO_MCP_HOST", "RATIO_MCP_PORT", "RATIO_MCP_ALLOWED_HOSTS"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def client():
    with TestClient(srv.create_http_app(), base_url="http://127.0.0.1:8000") as c:
        yield c


def _post(client, path, **headers):
    return client.post(path, json=INIT, headers={**HEADERS, **headers})


def test_path_secret_reaches_mcp(client):
    res = _post(client, f"/{SECRET}/mcp")
    assert res.status_code == 200
    assert '"name":"ratio-mcp"' in res.text


def test_path_secret_keeps_query_string(client):
    assert _post(client, f"/{SECRET}/mcp?x=1").status_code == 200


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
        ("/mcp", {"authorization": f"bearer {SECRET}"}),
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


def test_foreign_host_rejected_even_with_valid_secret(client):
    res = _post(client, f"/{SECRET}/mcp", host="evil.example")
    assert res.status_code == 421
    res = _post(client, "/mcp", authorization=f"Bearer {SECRET}", host="evil.example")
    assert res.status_code == 421


def test_foreign_origin_rejected_even_with_valid_secret(client):
    res = _post(client, f"/{SECRET}/mcp", origin="https://evil.example")
    assert res.status_code == 403


def test_lifespan_still_closes_service():
    with TestClient(srv.create_http_app(), base_url="http://127.0.0.1:8000"):
        service = srv._service
        assert service is not None and not service.session.closed
    assert service.session.closed


def test_secret_never_logged(caplog):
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
        env=env, capture_output=True, text=True, timeout=30,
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
