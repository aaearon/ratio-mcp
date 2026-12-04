"""Shared fakes for service-level tests."""

import asyncio
import copy
from typing import Any

from aioratio.models.charger import ChargerOverview

from tests.fixtures import load


def overview(name: str = "overview_idle", *, serial: str | None = None, **ind: Any) -> ChargerOverview:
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

    def __init__(self, *, chargers: list[ChargerOverview] | None = None,
                 reads: list[Any] | None = None, command: Any = None) -> None:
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
