"""Streamable HTTP is loopback-only by default and always validates Host/Origin."""

import pytest
from starlette.testclient import TestClient

from ratio_mcp import server as srv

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
    for name in ("RATIO_MCP_HOST", "RATIO_MCP_PORT", "RATIO_MCP_ALLOWED_HOSTS"):
        monkeypatch.delenv(name, raising=False)


def _post(options: dict, **headers) -> int:
    server = srv.create_http_server()
    app = server.streamable_http_app(transport_security=options["transport_security"])
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        return client.post("/mcp", json=INIT, headers={**HEADERS, **headers}).status_code


def test_default_bind_is_loopback():
    options = srv.http_options()
    assert options["host"] == "127.0.0.1"
    assert options["port"] == 8000
    assert options["transport_security"].enable_dns_rebinding_protection is True


def test_host_and_port_come_from_env(monkeypatch):
    monkeypatch.setenv("RATIO_MCP_HOST", "0.0.0.0")
    monkeypatch.setenv("RATIO_MCP_PORT", "9001")
    options = srv.http_options()
    assert (options["host"], options["port"]) == ("0.0.0.0", 9001)
    assert options["transport_security"].enable_dns_rebinding_protection is True


def test_protection_stays_on_for_non_loopback_bind(monkeypatch):
    monkeypatch.setenv("RATIO_MCP_HOST", "0.0.0.0")
    security = srv.http_options()["transport_security"]
    assert security.enable_dns_rebinding_protection is True
    assert "127.0.0.1:*" in security.allowed_hosts


def test_loopback_host_is_accepted():
    assert _post(srv.http_options()) == 200


def test_foreign_host_is_rejected():
    assert _post(srv.http_options(), host="evil.example") == 421


def test_foreign_origin_is_rejected():
    assert _post(srv.http_options(), origin="https://evil.example") == 403


def test_configured_allowed_host_is_accepted(monkeypatch):
    monkeypatch.setenv("RATIO_MCP_ALLOWED_HOSTS", "ratio.example.invalid, other.example.invalid")
    options = srv.http_options()
    assert _post(options, host="ratio.example.invalid") == 200
    assert (
        _post(options, host="ratio.example.invalid", origin="https://ratio.example.invalid") == 200
    )
    assert _post(options, host="evil.example") == 421
