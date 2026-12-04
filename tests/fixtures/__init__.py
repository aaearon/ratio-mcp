"""JSON fixtures; every key is verbatim from an APK ``$$serializer.java`` addElement().

Paths are under nl.ratio.ev.charger/sources/nl/ratio/ev/charger/. The values are
synthetic. Wrapper keys (``chargers``, ``vehicles``, ``userSettings``) are noted
where the serializer confirms them.
"""

import json
from pathlib import Path
from typing import Any

_DIR = Path(__file__).parent

SOURCES = {
    "overview_charging": "charger/data/data_source/ChargerModelDTO (+ ChargerStatusDTO, IndicatorsDTO, "
    "ChargeSessionStatusDTO, ChargerFirmwareStatusDTO, FirmwareUpdateJobDTO, LastUpdatedTimeStampsDTO, "
    "ChargerStatusErrorDTO); enum strings from domain/model/ChargingState",
    "overview_idle": "same as overview_charging",
    "session_history_page": "charger_history/domain/model/ChargeSessionHistoryResponse (nextToken via "
    "LazyTypeDeserializersKt.NEXT_TOKEN_KEY), Session, TimeDataModel; vehicles/domain/model/Vehicle",
    "vehicles": "vehicles/data/data_source/VehicleResponse ('vehicles'), vehicles/domain/model/Vehicle",
    "user_settings": "charger_settings/data/data_source/cloud/UserSettings (inner of GetUserSettingsResponse "
    "'userSettings'), ChargeModeSettings; domain/model/EnumDataClass, UpperLowerLimitSetting",
    "solar_settings": "charger_settings/data/data_source/cloud/SolarSettings (inner of "
    "GetSolarSettingsResponse 'solarSettings'); domain/model/UpperLowerLimitSetting",
    "charge_schedule": "charger_schedule/data/data_source/ChargeScheduleGetSettings, WeekScheduleData, "
    "ScheduledChargingSession, DelayedStartTimeOfDay, ChargingModeSettingDTO; domain ValueDTO/EnumDataClass",
    "diagnostics": "charger/data/data_source/cloud/ChargerDiagnostics$* serializers "
    "(NetworkStatus, Wifi, Ethernet, Ipv4, ProductInformation, ConnectivityController, MainController, "
    "OcppStatus, BackendStatus); ConfiguredCpms ('centralSystem')",
}


def load(name: str) -> Any:
    return json.loads((_DIR / f"{name}.json").read_text())
