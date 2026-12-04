"""Write tools: start and stop charging. Nothing else is ever exposed."""

from typing import Annotated

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import CallToolResult

from ratio_mcp import schemas
from ratio_mcp.tools.common import GetService, result, start_hint, stop_hint, tool

HA_WARNING = (
    "WARNING: this charger is also controlled by the Home Assistant OCPP integration and the "
    "Home Assistant ratio integration, which may override this command after it is applied "
    "(for example by re-enabling or disabling charging). "
)
OUTCOMES = (
    "Returns outcome: 'confirmed' = the new state was observed within the confirmation "
    "window (it can still be overridden afterwards); 'unconfirmed' = the command was sent but "
    "the state change was not observed in time, so verify with get_charger_status before "
    "retrying; 'already_stopped' = no charge session was active, nothing was sent; "
    "'refused' = the charger does not currently allow starting, nothing was sent."
)
SERIAL_DOC = "serial is optional when the account has exactly one charger."


def register(server: MCPServer, get_service: GetService) -> None:
    @tool(server, "start_charging", "Start Charging", start_hint,
          "Starts a charge session. " + HA_WARNING + OUTCOMES + " " + SERIAL_DOC
          + " vehicle_id (from list_vehicles) is optional.")
    async def start_charging(
        ctx: Context, serial: str | None = None, vehicle_id: str | None = None
    ) -> Annotated[CallToolResult, schemas.WriteResultOutput]:
        service = get_service(ctx)
        sn = await service.resolve_serial(serial)
        return result(dict(await service.start_charging(sn, vehicle_id)))

    @tool(server, "stop_charging", "Stop Charging", stop_hint,
          "Stops the active charge session. " + HA_WARNING + OUTCOMES + " " + SERIAL_DOC)
    async def stop_charging(
        ctx: Context, serial: str | None = None
    ) -> Annotated[CallToolResult, schemas.WriteResultOutput]:
        service = get_service(ctx)
        sn = await service.resolve_serial(serial)
        return result(dict(await service.stop_charging(sn)))
