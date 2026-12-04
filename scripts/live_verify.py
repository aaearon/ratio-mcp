"""Read-only smoke check against the LIVE Ratio account.

Opt-in only:  RATIO_LIVE=1 RATIO_EMAIL=... RATIO_PASSWORD=... \
              PYTHONPATH=src .venv/bin/python3 scripts/live_verify.py

Never calls start/stop or any set_* method. Output is key names and value shapes only:
no values, tokens or emails are printed. The token file defaults to ./.ratio-tokens.json
(override with RATIO_TOKEN_PATH); keep it out of git.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from ratio_mcp.errors import quiet_aioratio_logging, sanitise
from ratio_mcp.service import RatioService, indicators_output
from ratio_mcp.session import build_session
from ratio_mcp.tools.reads import _diagnostics, _schedule, _session, _solar, _user, _vehicle

DEFAULT_TOKEN_PATH = "./.ratio-tokens.json"
FAILED: list[str] = []


def shape(value: Any, depth: int = 0) -> Any:
    """Structure without contents: dict keys, list length, scalar type names."""
    if isinstance(value, dict):
        if depth >= 3:
            return "{...}"
        return {k: shape(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return f"list[{len(value)}]" + (f" of {shape(value[0], depth + 1)}" if value else "")
    return type(value).__name__


async def check(name: str, probe: Callable[[], Awaitable[Any]]) -> None:
    try:
        print(f"[ok]   {name}: {shape(await probe())}")
    except Exception as exc:  # sanitised: never print str(exc)
        FAILED.append(name)
        print(f"[FAIL] {name}: {sanitise(exc)}")


async def main() -> int:
    if os.environ.get("RATIO_LIVE") != "1":
        print("Set RATIO_LIVE=1 to run against the live account (read-only).")
        return 2
    email, password = os.environ.get("RATIO_EMAIL"), os.environ.get("RATIO_PASSWORD")
    if not email or not password:
        print("RATIO_EMAIL and RATIO_PASSWORD must be set.")
        return 2
    quiet_aioratio_logging()
    session = build_session()
    service = RatioService.create(
        email=email,
        password=password,
        token_path=os.environ.get("RATIO_TOKEN_PATH") or DEFAULT_TOKEN_PATH,
        session=session,
    )
    try:
        overviews: list[Any] = []

        async def chargers() -> Any:
            overviews.extend(await service.overview(fresh=True))
            return [
                {
                    "serial_number": o.serial_number,
                    "cloud_connection_state": o.cloud_connection_state,
                }
                for o in overviews
            ]

        await check("list_chargers", chargers)
        if not overviews:
            return 1
        sn = (
            await service.resolve_serial(None)
            if len(overviews) == 1
            else overviews[0].serial_number
        )
        client = service.client

        async def status() -> Any:
            ov = next(o for o in overviews if o.serial_number == sn)
            st = ov.charger_status
            return {
                "indicators": indicators_output(st.indicators if st else None),
                "is_charge_start_allowed": st.is_charge_start_allowed if st else None,
            }

        await check("status", status)
        await check("settings.user", lambda: _call(client.user_settings(sn), _user))
        await check("settings.solar", lambda: _call(client.solar_settings(sn), _solar))
        await check("settings.schedule", lambda: _call(client.charge_schedule(sn), _schedule))
        await check(
            "diagnostics", lambda: _call(client.diagnostics(sn), lambda d: _diagnostics(sn, d))
        )
        await check(
            "vehicles", lambda: _call(client.vehicles(), lambda vs: [_vehicle(v) for v in vs])
        )

        async def history() -> Any:
            page = await client.session_history()
            return {
                "sessions": [_session(s) for s in page.sessions[:1]],
                "next_token": page.next_token,
            }

        await check("session_history (one page)", history)
    finally:
        await session.close()
    print("FAILED: " + ", ".join(FAILED) if FAILED else "all read checks passed")
    return 1 if FAILED else 0


async def _call(coro: Awaitable[Any], build: Callable[[Any], Any]) -> Any:
    return build(await coro)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
