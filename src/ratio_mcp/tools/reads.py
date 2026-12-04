"""Read-only tools. Output is shaped by hand so nothing sensitive can slip through."""

import asyncio
from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Annotated, Any

from aioratio.models.charger import ChargerOverview
from aioratio.models.diagnostics import ChargerDiagnostics
from aioratio.models.settings import ChargeSchedule, SolarSettings, UserSettings
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult

from ratio_mcp import schemas
from ratio_mcp.context import AppContext
from ratio_mcp.errors import InvalidInput, sanitise
from ratio_mcp.service import RatioService, indicators_output
from ratio_mcp.tools.common import GetService, ToolContext, read_only, result, tool

SERIAL_DOC = "Charger serial number; optional when the account has exactly one charger."


def _drop_none(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


def _find(overviews: list[ChargerOverview], serial: str) -> ChargerOverview:
    for ov in overviews:
        if ov.serial_number == serial:
            return ov
    raise InvalidInput("unknown charger serial")


def _enum(s: Any) -> dict[str, Any] | None:
    if s is None:
        return None
    return {
        "value": s.value,
        "allowed_values": list(s.allowed_values),
        "is_change_allowed": s.is_change_allowed,
    }


def _limit(s: Any) -> dict[str, Any] | None:
    if s is None:
        return None
    return {"value": s.value, "lower": s.lower, "upper": s.upper}


def _user(u: UserSettings) -> dict[str, Any]:
    return {
        "start_mode": _enum(u.start_mode),
        "cable_settings": _enum(u.cable_settings),
        "charging_mode": _enum(u.charging_mode),
        "minimum_charging_current": _limit(u.minimum_charging_current),
        "maximum_charging_current": _limit(u.maximum_charging_current),
    }


def _solar(s: SolarSettings) -> dict[str, Any]:
    return {
        "pure_solar_starting_current": _limit(s.pure_solar_starting_current),
        "smart_solar_starting_current": _limit(s.smart_solar_starting_current),
        "sun_off_delay_minutes": _limit(s.sun_off_delay_minutes),
        "sun_on_delay_minutes": _limit(s.sun_on_delay_minutes),
    }


def _schedule(s: ChargeSchedule) -> dict[str, Any]:
    delayed = s.delayed_start
    return {
        "enabled": s.enabled,
        "schedule_type": s.schedule_type,
        "randomized_time_offset_enabled": s.randomized_time_offset_enabled,
        "delayed_start": None
        if delayed is None
        else {
            "begin_time_hour": delayed.begin_time_hour,
            "begin_time_minute": delayed.begin_time_minute,
            "charging_mode": delayed.charging_mode,
        },
        "slots": [
            {"days": list(x.days), "start": x.start, "end": x.end, "charging_mode": x.charging_mode}
            for x in s.slots
        ],
    }


def _diagnostics(serial: str, d: ChargerDiagnostics) -> dict[str, Any]:
    """Firmware, connection and backend status only: no SSID, IPs, gateway, netmask, CPMS URL
    or controller serials."""
    info = d.product_information
    net = d.network_status
    wifi = net.wifi if net else None
    eth = net.ethernet if net else None
    main = info.main_controller if info else None
    conn = info.connectivity_controller if info else None
    ocpp = d.ocpp_status
    return {
        "serial_number": serial,
        "main_controller": None
        if main is None
        else {
            "firmware_version": main.firmware_version,
            "hardware_version": main.hardware_version,
            "hardware_type": main.hardware_type,
        },
        "connectivity_controller": None
        if conn is None
        else {
            "firmware_version": conn.firmware_version,
            "hardware_version": conn.hardware_version,
        },
        "backend_connected": d.backend_status.connected if d.backend_status else None,
        "network": None
        if net is None
        else {
            "connection_medium": net.connection_medium,
            "is_time_synchronized": net.is_time_synchronized,
            "wifi_connected": wifi.connected if wifi else None,
            "wifi_rssi": wifi.rssi if wifi else None,
            "ethernet_connected": eth.connected if eth else None,
        },
        "ocpp": None if ocpp is None else {"enabled": ocpp.enabled, "connected": ocpp.connected},
    }


def _vehicle(v: Any) -> dict[str, Any]:
    return {
        "vehicle_id": v.vehicle_id,
        "vehicle_name": v.vehicle_name,
        "license_plate": v.license_plate,
        "vehicle_state": v.vehicle_state,
    }


def _session(s: Any) -> dict[str, Any]:
    return {
        "session_id": s.session_id,
        "charger_serial_number": s.charger_serial_number,
        "total_charging_energy_wh": s.total_charging_energy,
        "begin_time": s.begin.time if s.begin else None,
        "end_time": s.end.time if s.end else None,
        "vehicle": _vehicle(s.vehicle) if s.vehicle else None,
    }


def _parse_when(value: str | None, field: str) -> datetime | None:
    """ISO 8601 date or datetime; naive values are taken as UTC."""
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise InvalidInput(
            f"{field} must be an ISO 8601 date or datetime, e.g. 2025-12-01"
        ) from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


async def _section(coro: Awaitable[Any], build: Any) -> tuple[Any, str | None]:
    try:
        return build(await coro), None
    except Exception as exc:  # sanitised: never str(exc)
        return None, str(sanitise(exc))


def register(server: MCPServer[AppContext], get_service: GetService) -> None:
    def svc(ctx: ToolContext) -> RatioService:
        return get_service(ctx)

    @tool(
        server,
        "list_chargers",
        "List Chargers",
        read_only,
        "Read-only. Lists the chargers on the Ratio account with serial numbers and cloud "
        "connection state.",
    )
    async def list_chargers(
        ctx: ToolContext,
    ) -> Annotated[CallToolResult, schemas.ListChargersOutput]:
        overviews = await svc(ctx).overview()
        return result(
            {
                "chargers": [
                    {
                        "serial_number": o.serial_number,
                        "cloud_connection_state": o.cloud_connection_state,
                    }
                    for o in overviews
                ]
            }
        )

    @tool(
        server,
        "get_charger_status",
        "Get Charger Status",
        read_only,
        "Read-only. Live status of a charger: charging state, session activity, power, "
        "connected vehicle, whether start/stop is currently allowed, and firmware update "
        "status. " + SERIAL_DOC,
    )
    async def get_charger_status(
        ctx: ToolContext, serial: str | None = None
    ) -> Annotated[CallToolResult, schemas.ChargerStatusOutput]:
        service = svc(ctx)
        ov = _find(await service.overview(), await service.resolve_serial(serial))
        status, session, fw = (
            ov.charger_status,
            ov.charge_session_status,
            ov.charger_firmware_status,
        )
        return result(
            {
                "serial_number": ov.serial_number,
                "cloud_connection_state": ov.cloud_connection_state,
                "is_charge_start_allowed": status.is_charge_start_allowed if status else False,
                "is_charge_stop_allowed": status.is_charge_stop_allowed if status else False,
                "actual_charging_power_w": session.actual_charging_power if session else None,
                "vehicle_id": session.vehicle_id if session else None,
                "indicators": indicators_output(status.indicators if status else None),
                "firmware": None
                if fw is None
                else {
                    "update_available": fw.is_firmware_update_available,
                    "update_allowed": fw.is_firmware_update_allowed,
                    "update_status": fw.firmware_update_status,
                },
            }
        )

    @tool(
        server,
        "list_vehicles",
        "List Vehicles",
        read_only,
        "Read-only. Lists the vehicles on the account; vehicle_id can be passed to start_charging.",
    )
    async def list_vehicles(
        ctx: ToolContext,
    ) -> Annotated[CallToolResult, schemas.ListVehiclesOutput]:
        return result({"vehicles": [_vehicle(v) for v in await svc(ctx).client.vehicles()]})

    @tool(
        server,
        "get_settings",
        "Get Settings",
        read_only,
        "Read-only. User, solar and schedule settings of a charger. A section that fails is "
        "omitted and reported under errors. " + SERIAL_DOC,
    )
    async def get_settings(
        ctx: ToolContext, serial: str | None = None
    ) -> Annotated[CallToolResult, schemas.SettingsOutput]:
        service = svc(ctx)
        sn = await service.resolve_serial(serial)
        client = service.client
        parts = await asyncio.gather(
            _section(client.user_settings(sn), _user),
            _section(client.solar_settings(sn), _solar),
            _section(client.charge_schedule(sn), _schedule),
        )
        out: dict[str, Any] = {"serial_number": sn}
        errors: dict[str, str] = {}
        for name, (value, error) in zip(("user", "solar", "schedule"), parts, strict=True):
            if error is None:
                out[name] = value
            else:
                errors[name] = error
        if errors:
            out["errors"] = errors
        return result(out)

    @tool(
        server,
        "get_diagnostics",
        "Get Diagnostics",
        read_only,
        "Read-only. Redacted diagnostics: firmware versions, connection state and backend "
        "status only. Network addresses, SSID and server URLs are never returned. " + SERIAL_DOC,
    )
    async def get_diagnostics(
        ctx: ToolContext, serial: str | None = None
    ) -> Annotated[CallToolResult, schemas.DiagnosticsOutput]:
        service = svc(ctx)
        sn = await service.resolve_serial(serial)
        return result(_diagnostics(sn, await service.client.diagnostics(sn)))

    @tool(
        server,
        "get_session_history",
        "Get Session History",
        read_only,
        "Read-only. Returns ONE page of charge sessions, newest first. If next_token is "
        "present in the result, pass it back as next_token to fetch the next page. begin and "
        "end are optional ISO 8601 dates or datetimes (naive values are UTC), e.g. 2025-12-01.",
    )
    async def get_session_history(
        ctx: ToolContext,
        begin: str | None = None,
        end: str | None = None,
        next_token: str | None = None,
    ) -> Annotated[CallToolResult, schemas.SessionHistoryOutput]:
        begin_dt, end_dt = _parse_when(begin, "begin"), _parse_when(end, "end")
        page = await svc(ctx).client.session_history(
            begin_time=begin_dt, end_time=end_dt, next_token=next_token
        )
        return result(
            {"sessions": [_session(s) for s in page.sessions], "next_token": page.next_token}
        )
