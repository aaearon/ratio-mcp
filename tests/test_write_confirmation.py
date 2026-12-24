"""Write path: pre-read, single send, confirmation deadline, serialisation."""

import asyncio
import base64
import json
import time

import pytest
from aiohttp import web
from aioratio._transport import _CloudTransport
from aioratio.client import RatioClient
from aioratio.exceptions import (
    RatioApiError,
    RatioAuthError,
    RatioConnectionError,
    RatioRateLimitError,
)
from aioratio.token_store import MemoryTokenStore, TokenBundle

from ratio_mcp.schemas import WriteResultOutput
from ratio_mcp.service import RatioService
from ratio_mcp.session import build_session
from tests.fakes import Clock, FakeClient, charging, fast_sleep, idle, overview


def _svc(client: FakeClient, *, timeout: float = 0.5) -> RatioService:
    return RatioService(
        client, clock=Clock(), sleep=fast_sleep, confirm_timeout=timeout, poll_interval=0.001
    )


# --- start ------------------------------------------------------------------
async def test_start_confirmed_on_first_poll():
    client = FakeClient(reads=[idle("P1"), charging("P1")])
    out = await _svc(client).start_charging("P1")
    assert out["outcome"] == "confirmed"
    assert out["serial_number"] == "P1"
    assert out["indicators"]["charging_state"] == "Charging"
    assert out["indicators"]["is_charge_session_active"] is True
    assert client.commands == [("start", "P1", None)]


async def test_start_confirmed_on_later_poll():
    client = FakeClient(reads=[idle("P1"), idle("P1"), idle("P1"), charging("P1")])
    out = await _svc(client).start_charging("P1")
    assert out["outcome"] == "confirmed"
    assert len(client.read_calls) == 4
    assert len(client.commands) == 1


async def test_start_confirmed_by_state_alone():
    started = idle("P1", chargingState="ChargingWithVentilation", isChargeSessionActive=False)
    out = await _svc(FakeClient(reads=[idle("P1"), started])).start_charging("P1")
    assert out["outcome"] == "confirmed"


async def test_start_confirmed_by_session_flag_alone():
    started = idle("P1", chargingState="Standby", isChargeSessionActive=True)
    out = await _svc(FakeClient(reads=[idle("P1"), started])).start_charging("P1")
    assert out["outcome"] == "confirmed"


async def test_start_unconfirmed_on_timeout():
    client = FakeClient(reads=[idle("P1")])
    out = await _svc(client, timeout=0.05).start_charging("P1")
    assert out["outcome"] == "unconfirmed"
    assert len(client.commands) == 1
    assert out["indicators"]["charging_state"] == "VehicleDetected"


async def test_start_passes_vehicle_id_through():
    client = FakeClient(reads=[idle("P1"), charging("P1")])
    await _svc(client).start_charging("P1", vehicle_id="veh-9")
    assert client.commands == [("start", "P1", "veh-9")]


async def test_start_refused_when_not_allowed_sends_nothing():
    client = FakeClient(reads=[charging("P1")])
    out = await _svc(client).start_charging("P1")
    assert out["outcome"] == "refused"
    assert client.commands == []
    assert len(client.read_calls) == 1


async def test_start_refused_when_charger_status_missing():
    bare = overview("overview_idle")
    bare.charger_status = None
    client = FakeClient(reads=[bare])
    out = await _svc(client).start_charging("P1")
    assert out["outcome"] == "refused"
    assert client.commands == []


# --- stop -------------------------------------------------------------------
async def test_stop_confirmed():
    client = FakeClient(reads=[charging("P1"), idle("P1")])
    out = await _svc(client).stop_charging("P1")
    assert out["outcome"] == "confirmed"
    assert client.commands == [("stop", "P1")]


@pytest.mark.parametrize(
    "state",
    ["Disabled", "Standby", "VehicleDetected", "PausedByEVSE", "NoPower", "Offline", "Error"],
)
async def test_stop_confirmed_for_every_not_charging_state(state):
    stopped = idle("P1", chargingState=state, isChargeSessionActive=False)
    out = await _svc(FakeClient(reads=[charging("P1"), stopped])).stop_charging("P1")
    assert out["outcome"] == "confirmed"


async def test_stop_not_confirmed_while_session_still_active():
    still = idle("P1", chargingState="Standby", isChargeSessionActive=True)
    client = FakeClient(reads=[charging("P1"), still])
    out = await _svc(client, timeout=0.05).stop_charging("P1")
    assert out["outcome"] == "unconfirmed"


async def test_stop_not_confirmed_while_still_charging():
    client = FakeClient(reads=[charging("P1")])
    out = await _svc(client, timeout=0.05).stop_charging("P1")
    assert out["outcome"] == "unconfirmed"


async def test_stop_unknown_state_is_not_confirmed():
    odd = idle("P1", chargingState="SomethingNew", isChargeSessionActive=False)
    out = await _svc(FakeClient(reads=[charging("P1"), odd]), timeout=0.05).stop_charging("P1")
    assert out["outcome"] == "unconfirmed"


async def test_stop_on_idle_charger_is_already_stopped_and_sends_nothing():
    client = FakeClient(reads=[idle("P1")])
    out = await _svc(client).stop_charging("P1")
    assert out["outcome"] == "already_stopped"
    assert client.commands == []
    assert out["indicators"]["charging_state"] == "VehicleDetected"


# --- missing indicators ------------------------------------------------------
async def test_missing_indicators_object_never_confirms_stop():
    bare = overview("overview_idle")
    assert bare.charger_status is not None
    bare.charger_status.indicators = None
    client = FakeClient(reads=[charging("P1"), bare])
    out = await _svc(client, timeout=0.05).stop_charging("P1")
    assert out["outcome"] == "unconfirmed"


async def test_missing_charging_state_never_confirms_stop():
    nostate = idle("P1", chargingState=..., isChargeSessionActive=False)
    out = await _svc(FakeClient(reads=[charging("P1"), nostate]), timeout=0.05).stop_charging("P1")
    assert out["outcome"] == "unconfirmed"


async def test_missing_indicators_never_confirms_start():
    bare = overview("overview_idle")
    assert bare.charger_status is not None
    bare.charger_status.indicators = None
    out = await _svc(FakeClient(reads=[idle("P1"), bare]), timeout=0.05).start_charging("P1")
    assert out["outcome"] == "unconfirmed"


async def test_stop_with_missing_pre_read_indicators_is_not_already_stopped():
    bare = overview("overview_charging")
    assert bare.charger_status is not None
    bare.charger_status.indicators = None
    client = FakeClient(reads=[bare, idle("P1")])
    out = await _svc(client).stop_charging("P1")
    assert len(client.commands) == 1
    assert out["outcome"] == "confirmed"


# --- command failure: sent once, never retried -------------------------------
@pytest.mark.parametrize("err", [RatioConnectionError("x"), TimeoutError()])
async def test_command_connection_error_or_timeout_is_unconfirmed(err):
    client = FakeClient(reads=[idle("P1")], command=err)
    out = await _svc(client).start_charging("P1")
    assert out["outcome"] == "unconfirmed"
    assert "may have been applied" in out["note"]
    assert len(client.commands) == 1


async def test_command_error_polls_but_never_resends():
    client = FakeClient(reads=[idle("P1")], command=RatioConnectionError("x"))
    await _svc(client, timeout=0.05).start_charging("P1")
    assert len(client.commands) == 1


@pytest.mark.parametrize(
    "err",
    [RatioAuthError("x"), RatioApiError("x", status=500), RatioRateLimitError("x", status=429)],
)
async def test_other_command_errors_propagate_without_retry(err):
    client = FakeClient(reads=[idle("P1")], command=err)
    with pytest.raises(type(err)):
        await _svc(client).start_charging("P1")
    assert len(client.commands) == 1


async def test_pre_read_failure_sends_nothing():
    client = FakeClient(reads=[RatioConnectionError("x")])
    with pytest.raises(RatioConnectionError):
        await _svc(client).stop_charging("P1")
    assert client.commands == []


# --- confirmation phase robustness ------------------------------------------
async def test_poll_read_errors_are_tolerated_then_confirm():
    client = FakeClient(
        reads=[
            charging("P1"),
            RatioAuthError("wrong shape (blocked redirect)"),
            RatioConnectionError("x"),
            RatioApiError("x", status=503),
            idle("P1"),
        ]
    )
    out = await _svc(client).stop_charging("P1")
    assert out["outcome"] == "confirmed"


async def test_poll_read_errors_forever_is_unconfirmed():
    client = FakeClient(reads=[charging("P1"), RatioAuthError("x")])
    out = await _svc(client, timeout=0.05).stop_charging("P1")
    assert out["outcome"] == "unconfirmed"
    assert out.get("indicators") is None
    assert len(client.commands) == 1


async def test_confirmation_bounded_when_read_hangs():
    client = FakeClient(reads=[charging("P1"), "hang"])
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    out = await _svc(client, timeout=0.1).stop_charging("P1")
    assert out["outcome"] == "unconfirmed"
    assert loop.time() - t0 < 1.0


async def test_default_deadline_is_ten_seconds_polling_every_second():
    svc = RatioService(FakeClient(), clock=Clock())
    assert svc.confirm_timeout == 10
    assert svc.poll_interval == 1


async def test_polling_sleeps_between_reads():
    sleeps: list[float] = []

    async def rec(d: float) -> None:
        sleeps.append(d)
        await asyncio.sleep(0.001)

    client = FakeClient(reads=[idle("P1"), idle("P1"), charging("P1")])
    svc = RatioService(client, clock=Clock(), sleep=rec, confirm_timeout=1, poll_interval=1)
    await svc.start_charging("P1")
    assert sleeps and set(sleeps) == {1}


# --- result shape ------------------------------------------------------------
async def test_results_match_write_result_schema():
    out = await _svc(FakeClient(reads=[idle("P1"), charging("P1")])).start_charging("P1")
    assert set(out) <= set(WriteResultOutput.__annotations__)
    assert set(out["indicators"]) <= set(
        WriteResultOutput.__annotations__["indicators"].__args__[0].__annotations__
    )
    assert out["outcome"] in {"confirmed", "unconfirmed", "already_stopped", "refused"}


async def test_indicators_include_error_codes():
    client = FakeClient(reads=[idle("P1")])  # fixture has errorCode 12
    out = await _svc(client).stop_charging("P1")
    assert out["indicators"]["error_codes"] == [12]


# --- serialisation ----------------------------------------------------------
async def test_concurrent_writes_same_serial_are_serialised():
    gate = asyncio.Event()
    client = FakeClient(reads=[charging("P1"), idle("P1")], command=gate)
    svc = _svc(client)
    first = asyncio.create_task(svc.stop_charging("P1"))
    await client.command_started.wait()
    second = asyncio.create_task(svc.stop_charging("P1"))
    await asyncio.sleep(0.02)
    # Second write must not even have done its pre-read while the first command is in flight.
    assert client.read_calls == ["P1"]
    assert not second.done()
    gate.set()
    a, b = await asyncio.gather(first, second)
    assert sorted([a["outcome"], b["outcome"]]) == ["already_stopped", "confirmed"]
    assert len(client.commands) == 1


async def test_concurrent_writes_different_serials_not_blocked():
    client = FakeClient(reads=[charging("P1"), charging("P2"), idle("P1")], command="slow")
    svc = _svc(client)
    res = await asyncio.gather(svc.stop_charging("P1"), svc.stop_charging("P2"))
    assert len(client.commands) == 2
    assert all(r["outcome"] in ("confirmed", "unconfirmed") for r in res)


# --- 401 resend: wire sends vs library calls --------------------------------
class _StubAuth:
    def __init__(self) -> None:
        self.invalidations = 0

    async def get_access_token(self) -> str:
        return "TOKEN"

    async def invalidate_access_token(self, rejected_token: str | None = None) -> None:
        self.invalidations += 1


def _bundle() -> TokenBundle:
    seg = base64.urlsafe_b64encode(json.dumps({"sub": "u"}).encode()).rstrip(b"=").decode()
    return TokenBundle(
        access_token="A", id_token=f"h.{seg}.s", refresh_token="R", expires_at=time.time() + 3600
    )


async def test_401_resend_is_a_wire_level_duplicate_but_one_library_call():
    puts = {"n": 0}

    async def handler(request: web.Request) -> web.Response:
        if request.method == "PUT":
            puts["n"] += 1
            return web.Response(status=401 if puts["n"] == 1 else 200)
        return web.json_response({})

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    base = f"http://127.0.0.1:{port}"
    session = build_session(allowed_hosts={"127.0.0.1"}, allow_http_loopback=True)
    try:
        store = MemoryTokenStore()
        await store.save(_bundle())
        client = RatioClient(token_store=store, session=session, base_url=base)
        auth = _StubAuth()
        client._auth = auth
        client._transport = _CloudTransport(auth=auth, session=session, base_url=base)
        calls = {"n": 0}
        real = client.start_charge

        async def counted(*a, **k):
            calls["n"] += 1
            return await real(*a, **k)

        client.start_charge = counted
        # Pre-read and polls are GETs returning {} -> wrong shape (RatioApiError); stub them instead.
        reads = [idle("P1"), charging("P1")]

        async def fake_read(serial: str):
            return reads.pop(0) if len(reads) > 1 else reads[0]

        client.charger_overview = fake_read
        svc = RatioService(
            client, clock=Clock(), sleep=fast_sleep, confirm_timeout=0.5, poll_interval=0.001
        )
        out = await svc.start_charging("P1")
        assert out["outcome"] == "confirmed"
        assert calls["n"] == 1  # library method: exactly once
        assert puts["n"] == 2  # wire: 401 then resend (accepted residual risk, fact 6)
        assert auth.invalidations == 1
    finally:
        await session.close()
        await runner.cleanup()


async def test_blocked_redirect_during_polling_is_unconfirmed_not_a_crash():
    async def handler(request: web.Request) -> web.Response:
        raise web.HTTPFound("http://evil.invalid/")

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    base = f"http://127.0.0.1:{runner.addresses[0][1]}"
    session = build_session(allowed_hosts={"127.0.0.1"}, allow_http_loopback=True)
    try:
        store = MemoryTokenStore()
        await store.save(_bundle())
        client = RatioClient(token_store=store, session=session, base_url=base)
        auth = _StubAuth()
        client._transport = _CloudTransport(auth=auth, session=session, base_url=base)
        client._auth = auth
        sent = {"n": 0}
        real_pre = client.charger_overview

        async def pre_then_real(serial: str):
            if sent["n"] == 0:
                sent["n"] = 1
                return charging("P1")
            return await real_pre(serial)

        client.charger_overview = pre_then_real
        svc = RatioService(
            client, clock=Clock(), sleep=fast_sleep, confirm_timeout=0.1, poll_interval=0.001
        )
        out = await svc.stop_charging("P1")
        assert out["outcome"] == "unconfirmed"
    finally:
        await session.close()
        await runner.cleanup()


# --- already_stopped must use the same predicate as stop confirmation --------
@pytest.mark.parametrize("state", ["ChargingPaused", "Charging ", None])
async def test_stop_sends_when_pre_state_unknown_or_missing(state):
    pre = idle("P1", chargingState=state if state is not None else ..., isChargeSessionActive=False)
    client = FakeClient(reads=[pre, idle("P1")])
    out = await _svc(client).stop_charging("P1")
    assert len(client.commands) == 1
    assert out["outcome"] == "confirmed"


async def test_stop_sends_when_charging_with_session_flag_false():
    pre = charging("P1", isChargeSessionActive=False)
    client = FakeClient(reads=[pre, idle("P1")])
    out = await _svc(client).stop_charging("P1")
    assert len(client.commands) == 1
    assert out["outcome"] == "confirmed"


# --- ambiguous command failures: poll, never resend --------------------------
AMBIGUOUS = [
    RatioConnectionError("x"),
    TimeoutError(),
    RatioApiError("invalid JSON", status=200),
    RatioApiError("x", status=502),
    RatioApiError("x", status=503),
    RatioApiError("x", status=504),
]


@pytest.mark.parametrize("err", AMBIGUOUS)
async def test_ambiguous_failure_then_state_proves_it_is_confirmed(err):
    client = FakeClient(reads=[idle("P1"), charging("P1")], command=err)
    out = await _svc(client).start_charging("P1")
    assert out["outcome"] == "confirmed"
    assert len(client.commands) == 1


@pytest.mark.parametrize("err", AMBIGUOUS)
async def test_ambiguous_failure_without_proof_is_unconfirmed_after_polling(err):
    client = FakeClient(reads=[idle("P1")], command=err)
    out = await _svc(client, timeout=0.05).start_charging("P1")
    assert out["outcome"] == "unconfirmed"
    assert "may have been applied" in out["note"]
    assert len(client.commands) == 1
    assert len(client.read_calls) > 1  # polled after the failure


@pytest.mark.parametrize(
    "err",
    [
        RatioApiError("x", status=400),
        RatioApiError("x", status=404),
        RatioApiError("x", status=500),
        RatioApiError("x", status=501),
        RatioApiError("closed"),
        RatioAuthError("x"),
        RatioRateLimitError("x", status=429),
    ],
)
async def test_non_ambiguous_failures_propagate(err):
    client = FakeClient(reads=[idle("P1")], command=err)
    with pytest.raises(type(err)):
        await _svc(client).start_charging("P1")
    assert len(client.commands) == 1
    assert len(client.read_calls) == 1


async def test_command_deadline_counts_as_ambiguous_timeout():
    client = FakeClient(reads=[idle("P1"), charging("P1")], command="hang")
    svc = RatioService(
        client,
        clock=Clock(),
        sleep=fast_sleep,
        confirm_timeout=0.5,
        poll_interval=0.001,
        command_timeout=0.05,
    )
    out = await svc.start_charging("P1")
    assert out["outcome"] == "confirmed"
    assert len(client.commands) == 1


async def test_command_deadline_without_proof_is_unconfirmed():
    client = FakeClient(reads=[idle("P1")], command="hang")
    svc = RatioService(
        client,
        clock=Clock(),
        sleep=fast_sleep,
        confirm_timeout=0.05,
        poll_interval=0.001,
        command_timeout=0.05,
    )
    out = await svc.start_charging("P1")
    assert out["outcome"] == "unconfirmed"
    assert "may have been applied" in out["note"]


async def test_default_command_timeout_is_twenty_seconds():
    assert RatioService(FakeClient(), clock=Clock()).command_timeout == 20


# --- cache invalidation on the error path ------------------------------------
@pytest.mark.parametrize("err", [RatioConnectionError("x"), RatioApiError("x", status=503)])
async def test_cache_invalidated_after_ambiguous_failure(err):
    client = FakeClient(chargers=[idle("P1")], reads=[idle("P1")], command=err)
    svc = _svc(client, timeout=0.02)
    await svc.overview()
    await svc.start_charging("P1")
    await svc.overview()
    assert client.overview_calls == 2


async def test_cache_invalidated_after_propagating_failure():
    client = FakeClient(chargers=[idle("P1")], reads=[idle("P1")], command=RatioAuthError("x"))
    svc = _svc(client)
    await svc.overview()
    with pytest.raises(RatioAuthError):
        await svc.start_charging("P1")
    await svc.overview()
    assert client.overview_calls == 2
