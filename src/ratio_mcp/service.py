"""RatioService: shared client, TTL cache, serial resolution, confirmed start/stop.

The library command (``start_charge`` / ``stop_charge``) is called exactly once per write
and never retried here. Caveat (accepted risk): aioratio's transport itself resends a
request once after a 401, so the *wire* count can be 2 for one library call.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal, TypeGuard

from aioratio.client import RatioClient
from aioratio.exceptions import (
    RatioApiError,
    RatioConnectionError,
    RatioError,
    RatioRateLimitError,
)
from aioratio.models.charger import ChargerOverview, Indicators
from aioratio.token_store import JsonFileTokenStore

from ratio_mcp.errors import InvalidInput
from ratio_mcp.schemas import IndicatorsOutput, WriteResultOutput
from ratio_mcp.session import GuardedSession

CACHE_TTL = 15.0
CONFIRM_TIMEOUT = 10.0
COMMAND_TIMEOUT = 20.0
POLL_INTERVAL = 1.0

# APK domain/model/ChargingState enum.
CHARGING_STATES = frozenset({"Charging", "ChargingWithVentilation"})
NOT_CHARGING_STATES = frozenset(
    {"Disabled", "Standby", "VehicleDetected", "PausedByEVSE", "NoPower", "Offline", "Error"}
)

_MAYBE_APPLIED = "command did not complete; it may have been applied"
_AMBIGUOUS_5XX = frozenset({502, 503, 504})


def _is_ambiguous(exc: BaseException) -> bool:
    """True when the command may or may not have reached the charger."""
    if isinstance(exc, (RatioConnectionError, TimeoutError)):
        return True
    if isinstance(exc, RatioRateLimitError):
        return False
    if isinstance(exc, RatioApiError) and exc.status is not None:
        return exc.status < 400 or exc.status in _AMBIGUOUS_5XX
    return False


def indicators_output(ind: Indicators | None) -> IndicatorsOutput | None:
    if ind is None:
        return None
    return IndicatorsOutput(
        charging_state=ind.charging_state,
        is_charge_session_active=ind.is_charge_session_active,
        is_vehicle_connected=ind.is_vehicle_connected,
        is_charging_paused=ind.is_charging_paused,
        is_charging_authorized=ind.is_charging_authorized,
        is_charging_disabled=ind.is_charging_disabled,
        is_charging_disabled_reason=ind.is_charging_disabled_reason,
        is_power_reduced_by_dso=ind.is_power_reduced_by_dso,
        error_codes=[e.error_code for e in ind.errors],
    )


def _indicators(ov: ChargerOverview) -> Indicators | None:
    return ov.charger_status.indicators if ov.charger_status else None


def _start_confirmed(ind: Indicators | None) -> bool:
    if ind is None:
        return False
    return ind.is_charge_session_active or ind.charging_state in CHARGING_STATES


def _stop_confirmed(ind: Indicators | None) -> bool:
    if ind is None:
        return False
    return ind.charging_state in NOT_CHARGING_STATES and not ind.is_charge_session_active


def _is_client(client: RatioClient | Callable[[], RatioClient]) -> TypeGuard[RatioClient]:
    """Anything with the client API is a client; any other callable is a lazy factory."""
    return not callable(client) or hasattr(client, "charger_overview")


class RatioService:
    def __init__(
        self,
        client: RatioClient | Callable[[], RatioClient],
        *,
        session: GuardedSession | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        cache_ttl: float = CACHE_TTL,
        confirm_timeout: float = CONFIRM_TIMEOUT,
        command_timeout: float = COMMAND_TIMEOUT,
        poll_interval: float = POLL_INTERVAL,
    ) -> None:
        self._factory: Callable[[], RatioClient] | None = None
        self._client: RatioClient | None = None
        if _is_client(client):
            self._client = client
        elif callable(client):
            self._factory = client
        self.session = session
        self._clock = clock
        self._sleep = sleep or asyncio.sleep
        self.cache_ttl = cache_ttl
        self.confirm_timeout = confirm_timeout
        self.command_timeout = command_timeout
        self._generation = 0
        self.poll_interval = poll_interval
        self._cache: list[ChargerOverview] | None = None
        self._cached_at = 0.0
        self._cache_lock = asyncio.Lock()
        self._write_locks: dict[str, asyncio.Lock] = {}

    @classmethod
    def create(
        cls, *, email: str, password: str, token_path: str, session: GuardedSession, **kwargs: Any
    ) -> RatioService:
        """Production constructor: the client always gets the guarded session."""
        if not isinstance(session, GuardedSession):
            raise TypeError("session must be a GuardedSession")
        client = RatioClient(
            email=email,
            password=password,
            token_store=JsonFileTokenStore(token_path),
            session=session,
        )
        return cls(client, session=session, **kwargs)

    @property
    def client(self) -> RatioClient:
        if self._client is None:
            assert self._factory is not None
            self._client = self._factory()
        return self._client

    # -- reads ---------------------------------------------------------------
    async def overview(self, fresh: bool = False) -> list[ChargerOverview]:
        async with self._cache_lock:
            now = self._clock()
            if not fresh and self._cache is not None and now - self._cached_at < self.cache_ttl:
                return self._cache
            generation = self._generation
            data = await self.client.chargers_overview()
            if generation == self._generation:
                self._cache, self._cached_at = data, self._clock()
            return data

    def invalidate(self) -> None:
        self._generation += 1
        self._cache = None

    async def resolve_serial(self, serial: str | None) -> str:
        """Return a serial that belongs to this account, or raise InvalidInput.

        A caller-supplied serial is checked against the cached overview so arbitrary
        strings never reach a URL path or create a write lock.
        """
        serials = [o.serial_number for o in await self.overview()]
        if serial:
            if serial not in serials:
                raise InvalidInput("unknown charger serial")
            return serial
        if len(serials) == 1:
            return serials[0]
        if not serials:
            raise InvalidInput("no chargers found on this account")
        raise InvalidInput(f"multiple chargers; specify serial: {', '.join(serials)}")

    # -- writes --------------------------------------------------------------
    async def start_charging(self, serial: str, vehicle_id: str | None = None) -> WriteResultOutput:
        return await self._write("start", serial, vehicle_id)

    async def stop_charging(self, serial: str) -> WriteResultOutput:
        return await self._write("stop", serial, None)

    async def _write(
        self, kind: Literal["start", "stop"], serial: str, vehicle_id: str | None
    ) -> WriteResultOutput:
        lock = self._write_locks.setdefault(serial, asyncio.Lock())
        async with lock:
            pre = await self.client.charger_overview(serial)
            pre_ind = _indicators(pre)

            if kind == "stop":
                if _stop_confirmed(pre_ind):
                    return WriteResultOutput(
                        outcome="already_stopped",
                        serial_number=serial,
                        indicators=indicators_output(pre_ind),
                        note="no active charge session; nothing sent",
                    )
            elif not (pre.charger_status and pre.charger_status.is_charge_start_allowed):
                return WriteResultOutput(
                    outcome="refused",
                    serial_number=serial,
                    indicators=indicators_output(pre_ind),
                    note="charger does not currently allow starting a charge; nothing sent",
                )

            ambiguous = False
            try:
                async with asyncio.timeout(self.command_timeout):
                    if kind == "start":
                        await self.client.start_charge(serial, vehicle_id)
                    else:
                        await self.client.stop_charge(serial)
            except Exception as exc:
                if not _is_ambiguous(exc):
                    raise
                ambiguous = True
            finally:
                self.invalidate()

            result = await self._confirm(kind, serial)
            if ambiguous and result["outcome"] != "confirmed":
                result["note"] = _MAYBE_APPLIED
            return result

    async def _confirm(self, kind: Literal["start", "stop"], serial: str) -> WriteResultOutput:
        check = _start_confirmed if kind == "start" else _stop_confirmed
        last: Indicators | None = None
        try:
            async with asyncio.timeout(self.confirm_timeout):
                while True:
                    try:
                        ov = await self.client.charger_overview(serial)
                    except RatioError:
                        # Includes the misleading RatioAuthError for a blocked redirect.
                        ov = None
                    if ov is not None:
                        last = _indicators(ov)
                        if check(last):
                            return WriteResultOutput(
                                outcome="confirmed",
                                serial_number=serial,
                                indicators=indicators_output(last),
                            )
                    await self._sleep(self.poll_interval)
        except TimeoutError:
            return WriteResultOutput(
                outcome="unconfirmed",
                serial_number=serial,
                indicators=indicators_output(last),
                note="state change not observed within the confirmation window",
            )
