"""Output schemas validate through FastMCP; fixtures stay in sync with aioratio models."""

from typing import Annotated, Any

import pytest
from aioratio.models.charger import ChargerOverview
from aioratio.models.diagnostics import ChargerDiagnostics
from aioratio.models.history import SessionHistoryPage
from aioratio.models.settings import ChargeSchedule, SolarSettings, UserSettings
from aioratio.models.vehicle import Vehicle
from mcp.server.fastmcp.utilities.func_metadata import func_metadata
from mcp.types import CallToolResult, TextContent
from pydantic import ValidationError

from ratio_mcp import schemas

from .fixtures import SOURCES, load


def _validate_via_fastmcp(td, payload: dict) -> None:
    """Validate through FuncMetadata.convert_result, as FastMCP does in production."""

    def _stub() -> Annotated[CallToolResult, td]:  # pragma: no cover - body unused
        ...

    meta = func_metadata(_stub)
    assert meta.output_schema is not None
    result = CallToolResult(
        content=[TextContent(type="text", text="")], structuredContent=payload
    )
    meta.convert_result(result)


SCHEMA_NAMES = [
    "ListChargersOutput",
    "ChargerStatusOutput",
    "SettingsOutput",
    "DiagnosticsOutput",
    "ListVehiclesOutput",
    "SessionHistoryOutput",
    "WriteResultOutput",
]


@pytest.mark.parametrize("name", SCHEMA_NAMES)
def test_empty_and_error_payloads_validate(name):
    td = getattr(schemas, name)
    _validate_via_fastmcp(td, {})
    _validate_via_fastmcp(td, {"error": "internal error"})


def test_realistic_payloads_validate():
    _validate_via_fastmcp(
        schemas.ListChargersOutput,
        {"chargers": [{"serial_number": "P1", "cloud_connection_state": "Online"}]},
    )
    _validate_via_fastmcp(
        schemas.ChargerStatusOutput,
        {
            "serial_number": "P1",
            "cloud_connection_state": "Online",
            "is_charge_start_allowed": False,
            "is_charge_stop_allowed": True,
            "actual_charging_power_w": 7360,
            "vehicle_id": "veh-1",
            "indicators": {
                "charging_state": "Charging",
                "is_charge_session_active": True,
                "is_vehicle_connected": True,
                "error_codes": [12],
            },
            "firmware": {"update_available": True, "update_allowed": True, "update_status": "IDLE"},
        },
    )
    _validate_via_fastmcp(
        schemas.SettingsOutput,
        {
            "serial_number": "P1",
            "user": {
                "start_mode": {"value": "Auto", "allowed_values": ["Auto"], "is_change_allowed": True},
                "maximum_charging_current": {"value": 16.0, "lower": 6.0, "upper": 32.0},
            },
            "solar": {"sun_on_delay_minutes": {"value": 3.0}},
            "schedule": {
                "enabled": True,
                "slots": [{"days": ["monday"], "start": "23:00", "end": "06:30"}],
            },
            "errors": {"solar": "HTTP 500"},
        },
    )
    _validate_via_fastmcp(
        schemas.DiagnosticsOutput,
        {
            "serial_number": "P1",
            "main_controller": {"firmware_version": "2.4.0", "hardware_type": "Inspiro"},
            "connectivity_controller": {"firmware_version": "2.4.1"},
            "backend_connected": True,
            "network": {"connection_medium": "wifi", "wifi_connected": True, "wifi_rssi": -58},
            "ocpp": {"enabled": True, "connected": True},
        },
    )
    _validate_via_fastmcp(
        schemas.ListVehiclesOutput,
        {"vehicles": [{"vehicle_id": "v1", "vehicle_name": "EV", "license_plate": "AB"}]},
    )
    _validate_via_fastmcp(
        schemas.SessionHistoryOutput,
        {
            "sessions": [
                {
                    "session_id": "s1",
                    "total_charging_energy_wh": 9200,
                    "begin_time": 1764633600,
                    "end_time": 1764644400,
                }
            ],
            "next_token": None,
        },
    )


@pytest.mark.parametrize("outcome", ["confirmed", "unconfirmed", "already_stopped", "refused"])
def test_write_result_outcomes(outcome):
    _validate_via_fastmcp(
        schemas.WriteResultOutput,
        {
            "outcome": outcome,
            "serial_number": "P1",
            "indicators": {"charging_state": "Standby", "is_charge_session_active": False},
            "note": "n",
        },
    )


def test_write_result_rejects_unknown_outcome():
    with pytest.raises((ValidationError, ValueError)):
        _validate_via_fastmcp(schemas.WriteResultOutput, {"outcome": "maybe"})


def test_diagnostics_schema_has_no_network_identifiers():
    banned = ("ssid", "ip", "address", "gateway", "netmask", "url", "cpms")

    def keys(td, seen=None):
        out = set()
        for key, ann in td.__annotations__.items():
            out.add(key)
            for arg in (ann, *getattr(ann, "__args__", ())):
                if hasattr(arg, "__annotations__") and arg is not td:
                    out |= keys(arg)
        return out

    names = keys(schemas.DiagnosticsOutput)
    assert names
    for name in names:
        assert not any(b in name.lower().split("_") or b == name.lower() for b in banned), name


# ---------------------------------------------------------------------------
# Drift: every fixture key must be read by the aioratio model's from_dict.
# ---------------------------------------------------------------------------


class _Tracked(dict):
    """dict that records the key paths read through get/[]/in. Copies (dict(x)) are not reads."""

    def __init__(self, data: dict, path: str, seen: set[str]) -> None:
        super().__init__(data)
        self._path = path
        self._seen = seen

    def _wrap(self, key: str, value: Any) -> Any:
        path = f"{self._path}.{key}" if self._path else key
        if isinstance(value, dict):
            return _Tracked(value, path, self._seen)
        if isinstance(value, list):
            return [
                _Tracked(v, f"{path}[]", self._seen) if isinstance(v, dict) else v for v in value
            ]
        return value

    def get(self, key, default=None):
        if key in self:
            self._seen.add(f"{self._path}.{key}" if self._path else key)
            return self._wrap(key, dict.__getitem__(self, key))
        return default

    def __getitem__(self, key):
        self._seen.add(f"{self._path}.{key}" if self._path else key)
        return self._wrap(key, dict.__getitem__(self, key))


def _all_paths(value: Any, path: str = "") -> set[str]:
    out: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}" if path else key
            out.add(child_path)
            out |= _all_paths(child, child_path)
    elif isinstance(value, list):
        for item in value:
            out |= _all_paths(item, f"{path}[]")
    return out


def _consumed(model: Any, data: Any) -> set[str]:
    seen: set[str] = set()
    model.from_dict(_Tracked(data, "", seen))
    return seen


# Keys the APK serializers define (and the fixtures carry) that aioratio 0.13.0 does not read.
# Each case pins its list exactly, so the test fails if aioratio starts (or stops) reading one.

CASES = [
    ("overview_charging", ChargerOverview, set()),
    ("overview_idle", ChargerOverview, set()),
    ("session_history_page", SessionHistoryPage, set()),
    ("user_settings", UserSettings, {f"{k}.isChangeAllowed" for k in (
        "minimumChargingCurrent", "maximumChargingCurrent")}),
    ("solar_settings", SolarSettings, {f"{k}.isChangeAllowed" for k in (
        "smartSolarStartingCurrent", "pureSolarStartingCurrent",
        "sunOffDelayMinutes", "sunOnDelayMinutes")}),
    ("charge_schedule", ChargeSchedule, {
        "weekSchedule.isChangeAllowed", "weekSchedule.maxSessionsPerDay",
        "weekSchedule.chargingMode", "weekSchedule.chargingMode.value",
        "weekSchedule.chargingMode.isChangeAllowed", "weekSchedule.chargingMode.allowedValues",
        "enabled.isChangeAllowed", "randomizedTimeOffsetEnabled.isChangeAllowed",
        "scheduleType.isChangeAllowed", "scheduleType.allowedValues",
        "delayedStart.isChangeAllowed"}),
    ("diagnostics", ChargerDiagnostics, set()),
]


@pytest.mark.parametrize(("name", "model", "known_unread"), CASES)
def test_fixture_keys_consumed_by_aioratio(name, model, known_unread):
    data = load(name)
    unread = _all_paths(data) - _consumed(model, data)
    assert unread == known_unread, f"{name} ({SOURCES[name]})"


def test_vehicles_fixture_consumed():
    data = load("vehicles")
    seen: set[str] = set()
    for item in _Tracked(data, "", seen)["vehicles"]:
        Vehicle.from_dict(item)
    assert _all_paths(data) - seen == set()
