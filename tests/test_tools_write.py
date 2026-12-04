"""Write tools: structured results, HA warning in descriptions, sanitised errors."""

from typing import Any

import pytest
from aioratio.exceptions import RatioApiError
from mcp.server.mcpserver.exceptions import ToolError

from ratio_mcp import schemas

from .fakes import ToolClient, _validate_via_mcpserver, charging, idle, tool_server

SERIAL = "P00000000000001"


async def call(client: ToolClient, name: str, args: dict[str, Any] | None = None) -> Any:
    out = await tool_server(client).call_tool(name, args or {})
    return out[1] if isinstance(out, tuple) else out.structured_content


async def descriptions() -> dict[str, str]:
    return {t.name: t.description for t in await tool_server(ToolClient()).list_tools()}


async def test_start_confirmed_is_structured():
    client = ToolClient(
        chargers=[idle(SERIAL)],
        reads=[idle(SERIAL), charging(SERIAL)],
        command=None,
    )
    out = await call(client, "start_charging", {"vehicle_id": "veh-0001"})
    assert out["outcome"] == "confirmed"
    assert out["serial_number"] == SERIAL
    assert client.commands == [("start", SERIAL, "veh-0001")]
    _validate_via_mcpserver(schemas.WriteResultOutput, out)


async def test_stop_on_idle_charger_is_already_stopped():
    client = ToolClient(chargers=[idle(SERIAL)], reads=[idle(SERIAL)])
    out = await call(client, "stop_charging")
    assert out["outcome"] == "already_stopped"
    assert client.commands == []
    _validate_via_mcpserver(schemas.WriteResultOutput, out)


async def test_stop_confirmed():
    client = ToolClient(chargers=[charging(SERIAL)], reads=[charging(SERIAL), idle(SERIAL)])
    out = await call(client, "stop_charging", {"serial": SERIAL})
    assert out["outcome"] == "confirmed"
    assert client.commands == [("stop", SERIAL)]


async def test_start_unconfirmed_when_state_never_changes():
    client = ToolClient(chargers=[idle(SERIAL)], reads=[idle(SERIAL)])
    out = await call(client, "start_charging")
    assert out["outcome"] == "unconfirmed"
    assert "note" in out


async def test_descriptions_explain_outcomes_without_owner_warning():
    descs = await descriptions()
    for name in ("start_charging", "stop_charging"):
        text = descs[name]
        assert "OCPP" not in text and "Home Assistant" not in text
        for outcome in ("confirmed", "unconfirmed", "already_stopped", "refused"):
            assert outcome in text


async def test_write_errors_are_sanitised():
    err = RatioApiError('HTTP 500: {"token":"SECRET-BODY","url":"https://x.example/y"}', status=500)
    client = ToolClient(chargers=[idle(SERIAL)], reads=[err])
    with pytest.raises(ToolError) as exc:
        await call(client, "stop_charging")
    # MCPServer prefixes "Error executing tool ...: "; the tail is our fixed message.
    assert str(exc.value).endswith(": HTTP 500")
    for secret in ("SECRET-BODY", "x.example", "token"):
        assert secret not in str(exc.value)
        assert secret not in repr(exc.value.__cause__)


async def test_control_warning_is_appended_to_both_write_tools():
    server = tool_server(ToolClient(), control_warning="WARN-XYZ: other system controls this.")
    descs = {t.name: t.description for t in await server.list_tools()}
    for name in ("start_charging", "stop_charging"):
        assert "WARN-XYZ" in descs[name]
        assert "confirmed" in descs[name]
    assert "WARN-XYZ" not in descs["get_settings"]


@pytest.mark.parametrize("name", ["start_charging", "stop_charging"])
@pytest.mark.parametrize("bad", ["..", ".", "NOPE", "P0/x"])
async def test_writes_reject_unknown_serial_without_lock_or_request(name, bad):
    from mcp.server.mcpserver import MCPServer

    from ratio_mcp.service import RatioService
    from ratio_mcp.tools import register_tools

    client = ToolClient(chargers=[idle(SERIAL)], reads=[idle(SERIAL)])
    service = RatioService(client)
    server = MCPServer("t")
    register_tools(server, lambda ctx: service)
    with pytest.raises(ToolError, match="unknown charger serial"):
        await server.call_tool(name, {"serial": bad})
    assert service._write_locks == {}
    assert client.read_calls == [] and client.commands == []
