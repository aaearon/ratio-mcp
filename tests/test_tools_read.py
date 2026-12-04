"""Read tools: one test per tool, single-page history, partial settings failure, redaction."""

import json
from typing import Any

import pytest
from aioratio.exceptions import RatioApiError, RatioConnectionError
from mcp.server.mcpserver.exceptions import ToolError

from ratio_mcp import schemas

from .fakes import ToolClient, _validate_via_mcpserver, charging, idle, tool_server

SERIAL = "P00000000000001"


async def call(client: ToolClient, name: str, args: dict[str, Any] | None = None) -> Any:
    server = tool_server(client)
    out = await server.call_tool(name, args or {})
    # call_tool returns (content, structured) for structured-output tools
    return out[1] if isinstance(out, tuple) else out.structured_content


def one_charger() -> ToolClient:
    return ToolClient(chargers=[charging(SERIAL)], reads=[charging(SERIAL)])


async def test_list_chargers():
    out = await call(one_charger(), "list_chargers")
    assert out["chargers"][0]["serial_number"] == SERIAL
    _validate_via_mcpserver(schemas.ListChargersOutput, out)


async def test_get_charger_status():
    out = await call(one_charger(), "get_charger_status")
    assert out["serial_number"] == SERIAL
    assert out["indicators"]["is_charge_session_active"] is True
    assert out["actual_charging_power_w"]
    _validate_via_mcpserver(schemas.ChargerStatusOutput, out)


async def test_get_charger_status_unknown_serial():
    with pytest.raises(ToolError, match="unknown charger serial"):
        await call(one_charger(), "get_charger_status", {"serial": "NOPE"})


async def test_get_charger_status_needs_serial_when_several():
    client = ToolClient(chargers=[idle("A"), idle("B")])
    with pytest.raises(ToolError, match="specify serial"):
        await call(client, "get_charger_status")


async def test_list_vehicles():
    out = await call(one_charger(), "list_vehicles")
    assert out["vehicles"][0]["vehicle_id"] == "veh-0001"
    _validate_via_mcpserver(schemas.ListVehiclesOutput, out)


async def test_get_settings_all_sections():
    out = await call(one_charger(), "get_settings")
    assert out["serial_number"] == SERIAL
    assert out["user"]["charging_mode"]["value"] == "Smart"
    assert out["solar"]["smart_solar_starting_current"]["value"] == 8
    assert out["schedule"]["enabled"] is True
    assert "errors" not in out
    _validate_via_mcpserver(schemas.SettingsOutput, out)


async def test_get_settings_partial_failure_is_per_section_and_sanitised():
    client = one_charger()
    client.solar = RatioApiError('HTTP 500: {"token":"SECRET-BODY"}', status=500)
    client.schedule = RatioConnectionError("Cannot connect to https://evil.example/x?t=SECRET-BODY")
    out = await call(client, "get_settings")
    assert out["user"]["charging_mode"]["value"] == "Smart"
    assert "solar" not in out and "schedule" not in out
    assert out["errors"] == {"solar": "HTTP 500", "schedule": "unreachable"}
    assert "SECRET-BODY" not in json.dumps(out)
    _validate_via_mcpserver(schemas.SettingsOutput, out)


async def test_get_diagnostics_is_redacted():
    out = await call(one_charger(), "get_diagnostics")
    _validate_via_mcpserver(schemas.DiagnosticsOutput, out)
    assert out["main_controller"]["firmware_version"] == "2.4.0"
    assert out["connectivity_controller"]["firmware_version"] == "2.4.1"
    assert out["backend_connected"] is True
    blob = json.dumps(out)
    for secret in (
        "ExampleNet",
        "192.0.2.23",
        "192.0.2.1",
        "255.255.255.0",
        "10.9.8.7",
        "10.9.0.1",
        "255.255.0.0",
        "HomeAssistant",
        "CC0000000001",
        "MC0000000001",
    ):
        assert secret not in blob
    for key in ("ssid", "ipv4", "gateway", "netmask", "address", "cpms", "url"):
        assert key not in blob.lower()


async def test_get_session_history_returns_exactly_one_page():
    client = one_charger()
    out = await call(client, "get_session_history", {"next_token": "tok-in"})
    assert len(client.history_calls) == 1
    assert client.history_calls[0]["next_token"] == "tok-in"
    assert out["next_token"] == "tok-page-2"
    assert [s["session_id"] for s in out["sessions"]] == ["sess-0002", "sess-0001"]
    assert out["sessions"][0]["begin_time"] == 1764720000
    assert out["sessions"][0]["total_charging_energy_wh"] == 18400
    assert out["sessions"][0]["vehicle"]["vehicle_id"] == "veh-0001"
    _validate_via_mcpserver(schemas.SessionHistoryOutput, out)


async def test_get_session_history_parses_iso_dates():
    client = one_charger()
    await call(
        client, "get_session_history", {"begin": "2025-12-01", "end": "2025-12-02T10:00:00Z"}
    )
    kw = client.history_calls[0]
    assert int(kw["begin_time"].timestamp()) == 1764547200
    assert int(kw["end_time"].timestamp()) == 1764669600


@pytest.mark.parametrize("field", ["begin", "end"])
async def test_get_session_history_rejects_bad_dates(field):
    client = one_charger()
    with pytest.raises(ToolError, match="ISO 8601"):
        await call(client, "get_session_history", {field: "yesterday"})
    assert client.history_calls == []


async def test_read_errors_are_sanitised():
    client = one_charger()
    client.vehicle_list = RatioApiError('HTTP 403: {"token":"SECRET-BODY"}', status=403)
    with pytest.raises(ToolError) as exc:
        await call(client, "list_vehicles")
    assert str(exc.value).endswith(": HTTP 403")
    assert "SECRET-BODY" not in str(exc.value)


@pytest.mark.parametrize("name", ["get_settings", "get_diagnostics", "get_charger_status"])
@pytest.mark.parametrize("bad", ["..", ".", "P0/x", "NOPE"])
async def test_reads_reject_unknown_serial_before_request(name, bad):
    client = one_charger()
    with pytest.raises(ToolError, match="unknown charger serial"):
        await call(client, name, {"serial": bad})
    assert client.read_calls == []
