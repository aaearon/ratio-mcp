"""The exact tool surface and its MCP annotations."""

from .fakes import ToolClient, tool_server

READS = {
    "list_chargers",
    "get_charger_status",
    "list_vehicles",
    "get_settings",
    "get_diagnostics",
    "get_session_history",
}
WRITES = {"start_charging", "stop_charging"}


async def tools():
    return {t.name: t for t in await tool_server(ToolClient()).list_tools()}


async def test_exact_tool_set():
    assert set(await tools()) == READS | WRITES


async def test_no_forbidden_tools():
    for name in await tools():
        assert not name.startswith(("set_", "add_", "remove_", "delete_", "update_"))
        for banned in ("ocpp", "firmware", "vehicle_add", "ble", "grant", "upgrade"):
            assert banned not in name


async def test_read_hints():
    found = await tools()
    for name in READS:
        a = found[name].annotations
        assert a.read_only_hint is True and a.open_world_hint is True, name


async def test_start_hints():
    a = (await tools())["start_charging"].annotations
    assert (a.read_only_hint, a.destructive_hint, a.idempotent_hint) == (False, False, False)


async def test_stop_hints():
    a = (await tools())["stop_charging"].annotations
    assert (a.read_only_hint, a.destructive_hint, a.idempotent_hint) == (False, True, True)


async def test_every_tool_has_title_and_output_schema():
    for name, t in (await tools()).items():
        assert t.title, name
        assert t.output_schema, name
