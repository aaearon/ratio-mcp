"""TypedDict schemas for MCP tool structured output.

Each tool returns `Annotated[CallToolResult, <TypedDict>]`; MCPServer derives the output
schema and validates `structuredContent`. `total=False` keeps every field optional so
error paths can return a minimal `{"error": ...}` dict.
"""

from typing import Literal

from typing_extensions import TypedDict


class IndicatorsOutput(TypedDict, total=False):
    charging_state: str | None
    is_charge_session_active: bool
    is_vehicle_connected: bool
    is_charging_paused: bool
    is_charging_authorized: bool | None
    is_charging_disabled: bool
    is_charging_disabled_reason: str | None
    is_power_reduced_by_dso: bool
    error_codes: list[int]


class FirmwareOutput(TypedDict, total=False):
    update_available: bool
    update_allowed: bool
    update_status: str | None


# -- list_chargers ----------------------------------------------------------


class ChargerSummary(TypedDict, total=False):
    serial_number: str
    cloud_connection_state: str | None


class ListChargersOutput(TypedDict, total=False):
    chargers: list[ChargerSummary]
    error: str


# -- get_charger_status -----------------------------------------------------


class ChargerStatusOutput(TypedDict, total=False):
    serial_number: str
    cloud_connection_state: str | None
    is_charge_start_allowed: bool
    is_charge_stop_allowed: bool
    actual_charging_power_w: int | None
    vehicle_id: str | None
    indicators: IndicatorsOutput | None
    firmware: FirmwareOutput | None
    error: str


# -- get_settings -----------------------------------------------------------


class EnumSettingOutput(TypedDict, total=False):
    value: str | None
    allowed_values: list[str]
    is_change_allowed: bool


class LimitSettingOutput(TypedDict, total=False):
    value: float | None
    lower: float | None
    upper: float | None


class UserSettingsOutput(TypedDict, total=False):
    start_mode: EnumSettingOutput | None
    cable_settings: EnumSettingOutput | None
    charging_mode: EnumSettingOutput | None
    minimum_charging_current: LimitSettingOutput | None
    maximum_charging_current: LimitSettingOutput | None


class SolarSettingsOutput(TypedDict, total=False):
    pure_solar_starting_current: LimitSettingOutput | None
    smart_solar_starting_current: LimitSettingOutput | None
    sun_off_delay_minutes: LimitSettingOutput | None
    sun_on_delay_minutes: LimitSettingOutput | None


class ScheduleSlotOutput(TypedDict, total=False):
    days: list[str]
    start: str | None
    end: str | None
    charging_mode: str | None


class DelayedStartOutput(TypedDict, total=False):
    begin_time_hour: int
    begin_time_minute: int
    charging_mode: str | None


class ScheduleOutput(TypedDict, total=False):
    enabled: bool
    schedule_type: str | None
    randomized_time_offset_enabled: bool
    delayed_start: DelayedStartOutput | None
    slots: list[ScheduleSlotOutput]


class SettingsOutput(TypedDict, total=False):
    serial_number: str
    user: UserSettingsOutput | None
    solar: SolarSettingsOutput | None
    schedule: ScheduleOutput | None
    errors: dict[str, str]  # per-section failure messages (sanitised)
    error: str


# -- get_diagnostics (redacted: no SSID, IPs, gateway, netmask, CPMS URL) ---


class ControllerOutput(TypedDict, total=False):
    firmware_version: str | None
    hardware_version: str | None
    hardware_type: str | None


class NetworkOutput(TypedDict, total=False):
    connection_medium: str | None
    is_time_synchronized: bool | None
    wifi_connected: bool | None
    wifi_rssi: int | None
    ethernet_connected: bool | None


class OcppOutput(TypedDict, total=False):
    enabled: bool | None
    connected: bool | None


class DiagnosticsOutput(TypedDict, total=False):
    serial_number: str
    main_controller: ControllerOutput | None
    connectivity_controller: ControllerOutput | None
    backend_connected: bool | None
    network: NetworkOutput | None
    ocpp: OcppOutput | None
    error: str


# -- list_vehicles ----------------------------------------------------------


class VehicleOutput(TypedDict, total=False):
    vehicle_id: str | None
    vehicle_name: str | None
    license_plate: str | None
    vehicle_state: str | None


class ListVehiclesOutput(TypedDict, total=False):
    vehicles: list[VehicleOutput]
    error: str


# -- get_session_history ----------------------------------------------------


class SessionOutput(TypedDict, total=False):
    session_id: str
    charger_serial_number: str | None
    total_charging_energy_wh: int
    begin_time: int | None
    end_time: int | None
    vehicle: VehicleOutput | None


class SessionHistoryOutput(TypedDict, total=False):
    sessions: list[SessionOutput]
    next_token: str | None
    error: str


# -- start_charging / stop_charging ----------------------------------------


class WriteResultOutput(TypedDict, total=False):
    outcome: Literal["confirmed", "unconfirmed", "already_stopped", "refused"]
    serial_number: str
    indicators: IndicatorsOutput | None
    note: str
    error: str
