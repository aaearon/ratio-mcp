"""RatioService: serial resolution, TTL cache, construction."""

import asyncio
from typing import Any

import pytest
from aioratio.client import RatioClient

from ratio_mcp.errors import InvalidInput
from ratio_mcp.service import RatioService
from ratio_mcp.session import build_session
from tests.fakes import Clock, FakeClient, charging, idle


def _svc(client: FakeClient, clock: Clock | None = None) -> RatioService:
    return RatioService(client, clock=clock or Clock(), sleep=None)


async def test_resolve_serial_single_charger():
    svc = _svc(FakeClient(chargers=[idle("P1")]))
    assert await svc.resolve_serial(None) == "P1"


async def test_resolve_serial_known_serial_passes():
    client = FakeClient(chargers=[idle("P1"), idle("P2")])
    assert await _svc(client).resolve_serial("P2") == "P2"


@pytest.mark.parametrize("bad", ["..", ".", "NOPE", "P1/../x", "P1/x", "p1", " P1"])
async def test_resolve_serial_rejects_unknown(bad):
    client = FakeClient(chargers=[idle("P1")])
    svc = _svc(client)
    with pytest.raises(InvalidInput) as exc:
        await svc.resolve_serial(bad)
    assert str(exc.value) == "unknown charger serial"


async def test_resolve_serial_several_lists_serials():
    svc = _svc(FakeClient(chargers=[idle("P1"), idle("P2")]))
    with pytest.raises(InvalidInput) as exc:
        await svc.resolve_serial(None)
    assert "P1" in str(exc.value) and "P2" in str(exc.value)


async def test_resolve_serial_none_found():
    with pytest.raises(InvalidInput, match="no chargers"):
        await _svc(FakeClient(chargers=[])).resolve_serial(None)


async def test_overview_cache_hit_within_ttl():
    client, clock = FakeClient(chargers=[idle("P1")]), Clock()
    svc = _svc(client, clock)
    await svc.overview()
    clock.now += 14.9
    await svc.overview()
    assert client.overview_calls == 1


async def test_overview_cache_expires_after_ttl():
    client, clock = FakeClient(chargers=[idle("P1")]), Clock()
    svc = _svc(client, clock)
    await svc.overview()
    clock.now += 15.0
    await svc.overview()
    assert client.overview_calls == 2


async def test_overview_fresh_bypasses_cache():
    client = FakeClient(chargers=[idle("P1")])
    svc = _svc(client)
    await svc.overview()
    await svc.overview(fresh=True)
    assert client.overview_calls == 2


async def test_overview_failure_is_not_cached():
    client = FakeClient(chargers=[idle("P1")])
    svc = _svc(client)
    boom = RuntimeError("x")

    async def fail():
        raise boom

    real = client.chargers_overview
    client.chargers_overview = fail
    with pytest.raises(RuntimeError):
        await svc.overview()
    client.chargers_overview = real
    assert [o.serial_number for o in await svc.overview()] == ["P1"]


async def test_cache_invalidated_after_write():
    client = FakeClient(chargers=[charging("P1")], reads=[charging("P1"), idle("P1")])
    svc = RatioService(client, clock=Clock(), sleep=None, confirm_timeout=1, poll_interval=0.001)
    await svc.overview()
    await svc.stop_charging("P1")
    await svc.overview()
    assert client.overview_calls == 2


async def test_factory_is_called_lazily_once():
    made: list[FakeClient] = []

    def factory() -> FakeClient:
        made.append(FakeClient(chargers=[idle("P1")]))
        return made[0]

    svc = RatioService(factory, clock=Clock())
    assert made == []
    await svc.overview(fresh=True)
    await svc.overview(fresh=True)
    assert len(made) == 1


async def test_create_always_uses_the_supplied_guarded_session(tmp_path):
    session = build_session()
    try:
        svc = RatioService.create(
            email="a@example.com",
            password="pw",
            token_path=str(tmp_path / "t.json"),
            session=session,
        )
        assert svc.session is session
        client = svc.client
        assert isinstance(client, RatioClient)
        assert client._session is session
        assert client._supplied_session is True
    finally:
        await session.close()


def test_create_rejects_unguarded_session(tmp_path):
    unguarded: Any = object()
    with pytest.raises(TypeError):
        RatioService.create(
            email="a@example.com",
            password="pw",
            token_path=str(tmp_path / "t.json"),
            session=unguarded,
        )


async def test_stale_overview_fetch_does_not_repopulate_cache_after_invalidate():
    client = FakeClient(chargers=[idle("P1")])
    client.overview_gate = asyncio.Event()
    svc = _svc(client)
    task = asyncio.create_task(svc.overview())
    await asyncio.sleep(0.01)  # fetch in flight
    svc.invalidate()
    client.overview_gate.set()
    await task
    client.overview_gate = None
    await svc.overview()
    assert client.overview_calls == 2
