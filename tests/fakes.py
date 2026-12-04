"""Shared fakes for service-level tests."""

import asyncio
import copy
from typing import Annotated, Any

from aioratio.models.charger import ChargerOverview
from aioratio.models.diagnostics import ChargerDiagnostics
from aioratio.models.history import SessionHistoryPage
from aioratio.models.settings import ChargeSchedule, SolarSettings, UserSettings
from aioratio.models.vehicle import Vehicle
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.utilities.func_metadata import func_metadata
from mcp.types import CallToolResult, TextContent

from tests.fixtures import load


def overview(
    name: str = "overview_idle", *, serial: str | None = None, **ind: Any
) -> ChargerOverview:
    """Build a ChargerOverview from a fixture; ``ind`` overrides wire-key indicators.

    A value of ``...`` deletes the key; ``indicators=None`` is not supported (use raw()).
    """
    data = copy.deepcopy(load(name))
    if serial:
        data["serialNumber"] = serial
    for key, value in ind.items():
        if value is ...:
            data["chargerStatus"]["indicators"].pop(key, None)
        else:
            data["chargerStatus"]["indicators"][key] = value
    return ChargerOverview.from_dict(data)


def charging(serial: str | None = None, **ind: Any) -> ChargerOverview:
    return overview("overview_charging", serial=serial, **ind)


def idle(serial: str | None = None, **ind: Any) -> ChargerOverview:
    return overview("overview_idle", serial=serial, **ind)


class FakeClient:
    """Scripted stand-in for RatioClient. Each script entry is a value, an exception
    (raised), or the string ``"hang"`` (never returns)."""

    def __init__(
        self,
        *,
        chargers: list[ChargerOverview] | None = None,
        reads: list[Any] | None = None,
        command: Any = None,
    ) -> None:
        self.chargers = chargers or []
        self.reads = list(reads or [])
        self.command = command
        self.overview_calls = 0
        self.read_calls: list[str] = []
        self.commands: list[tuple[Any, ...]] = []
        self.events: list[str] = []
        self.command_started = asyncio.Event()
        self.overview_gate: asyncio.Event | None = None

    async def chargers_overview(self) -> list[ChargerOverview]:
        self.overview_calls += 1
        result = list(self.chargers)
        if self.overview_gate is not None:
            await self.overview_gate.wait()
        return result

    async def charger_overview(self, serial: str) -> ChargerOverview:
        self.read_calls.append(serial)
        self.events.append("read")
        item = self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]
        if item == "hang":
            await asyncio.Event().wait()
        if isinstance(item, BaseException):
            raise item
        return item

    async def _cmd(self, *args: Any) -> None:
        self.commands.append(args)
        self.events.append("command")
        if isinstance(self.command, BaseException):
            raise self.command
        if self.command == "slow":
            await asyncio.sleep(0.05)
        if self.command == "hang":
            await asyncio.Event().wait()
        if isinstance(self.command, asyncio.Event):
            self.command_started.set()
            await self.command.wait()

    async def start_charge(self, serial: str, vehicle_id: str | None = None) -> None:
        await self._cmd("start", serial, vehicle_id)

    async def stop_charge(self, serial: str) -> None:
        await self._cmd("stop", serial)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def fast_sleep(_: float) -> None:
    await asyncio.sleep(0.001)


def _validate_via_mcpserver(td, payload: dict) -> None:
    """Validate through FuncMetadata.convert_result, as MCPServer does in production."""

    def _stub() -> Annotated[CallToolResult, td]:  # pragma: no cover - body unused
        ...

    meta = func_metadata(_stub)
    assert meta.output_schema is not None
    result = CallToolResult(content=[TextContent(type="text", text="")], structured_content=payload)
    meta.convert_result(result)


class ToolClient(FakeClient):
    """FakeClient plus the read endpoints the tools use; each may be an exception."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.user: Any = UserSettings.from_dict(load("user_settings"))
        self.solar: Any = SolarSettings.from_dict(load("solar_settings"))
        self.schedule: Any = ChargeSchedule.from_dict(load("charge_schedule"))
        self.diag: Any = ChargerDiagnostics.from_dict(load("diagnostics"))
        self.page: Any = SessionHistoryPage.from_dict(load("session_history_page"))
        self.vehicle_list: Any = [Vehicle.from_dict(v) for v in load("vehicles")["vehicles"]]
        self.history_calls: list[dict[str, Any]] = []

    @staticmethod
    def _get(value: Any) -> Any:
        if isinstance(value, BaseException):
            raise value
        return value

    async def user_settings(self, serial: str) -> Any:
        return self._get(self.user)

    async def solar_settings(self, serial: str) -> Any:
        return self._get(self.solar)

    async def charge_schedule(self, serial: str) -> Any:
        return self._get(self.schedule)

    async def diagnostics(self, serial: str) -> Any:
        return self._get(self.diag)

    async def vehicles(self) -> Any:
        return self._get(self.vehicle_list)

    async def session_history(self, **kwargs: Any) -> Any:
        self.history_calls.append(kwargs)
        return self._get(self.page)


def tool_server(client: FakeClient, control_warning: str = "") -> MCPServer:
    """A MCPServer server with the tools registered against a RatioService over ``client``."""
    from ratio_mcp.service import RatioService
    from ratio_mcp.tools import register_tools

    service = RatioService(client, sleep=fast_sleep, poll_interval=0.001, confirm_timeout=0.05)
    server = MCPServer("test")
    register_tools(server, lambda ctx: service, control_warning)
    return server
