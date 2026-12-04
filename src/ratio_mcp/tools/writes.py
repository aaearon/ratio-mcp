"""Write tools: start and stop charging. Nothing else is ever exposed."""

from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult

from ratio_mcp import schemas
from ratio_mcp.context import AppContext
from ratio_mcp.tools.common import GetService, ToolContext, result, start_hint, stop_hint, tool

OUTCOMES = (
    "Returns outcome: 'confirmed' = the new state was observed within the confirmation "
    "window (it can still be overridden afterwards); 'unconfirmed' = the command was sent but "
    "the state change was not observed in time, so verify with get_charger_status before "
    "retrying; 'already_stopped' = no charge session was active, nothing was sent; "
    "'refused' = the charger does not currently allow starting, nothing was sent."
)
SERIAL_DOC = "serial is optional when the account has exactly one charger."


def register(
    server: MCPServer[AppContext], get_service: GetService, control_warning: str = ""
) -> None:
    extra = f" {control_warning}" if control_warning else ""

    @tool(
        server,
        "start_charging",
        "Start Charging",
        start_hint,
        "Starts a charge session. "
        + OUTCOMES
        + " "
        + SERIAL_DOC
        + " vehicle_id (from list_vehicles) is optional."
        + extra,
    )
    async def start_charging(
        ctx: ToolContext, serial: str | None = None, vehicle_id: str | None = None
    ) -> Annotated[CallToolResult, schemas.WriteResultOutput]:
        service = get_service(ctx)
        sn = await service.resolve_serial(serial)
        return result(dict(await service.start_charging(sn, vehicle_id)))

    @tool(
        server,
        "stop_charging",
        "Stop Charging",
        stop_hint,
        "Stops the active charge session. " + OUTCOMES + " " + SERIAL_DOC + extra,
    )
    async def stop_charging(
        ctx: ToolContext, serial: str | None = None
    ) -> Annotated[CallToolResult, schemas.WriteResultOutput]:
        service = get_service(ctx)
        sn = await service.resolve_serial(serial)
        return result(dict(await service.stop_charging(sn)))
