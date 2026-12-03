"""B30: the gateway's socket path when the database or Redis hangs, end to end (the gateway on a real port,
its real engine, Redis and feed, `websockets` clients).

On 2 Dec 2026 the staging gateway accepted sockets and sent nothing until a restart, with `/healthz` and
`/readyz` both 200. Reproduced on `main` (B30 plan §1): a pooled connection that stops answering hangs a
snapshot read with no bound, and every socket subscribing that drop waits on it, open and silent, pongs
flowing. Here the gateway's read-only engine (or its Redis) goes through `tests/_tcp_proxy.py`; `stall()`
freezes the connections open then (a peer gone without a reset), `stall(new=True)` every later one too (a
server that accepts and never answers).

The bounds are the gateway's own (`GATEWAY_READ_TIMEOUT_S` 1 s or 0.5 s here); each wait in the tests is a
guard at least 4× the time it guards (B13a, `tests/meta/timed_in_verify.py`).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit, urlunsplit

import httpx
import pytest
from websockets.exceptions import ConnectionClosed

from app.modules.live.source import DbLiveSource
from tests._bidders import live_drop
from tests._db import DbUrls
from tests._engine import wait_until
from tests._gateway import GatewayRig, running_gateway
from tests._tcp_proxy import TcpProxy

pytestmark = pytest.mark.slow


def _via(url: str, port: int) -> str:
    """`url` with its host and port replaced by the proxy's (user, password and path kept)."""
    parts = urlsplit(url)
    head = parts.netloc.rsplit("@", 1)[0] + "@" if "@" in parts.netloc else ""
    return urlunsplit(parts._replace(netloc=f"{head}127.0.0.1:{port}"))


@asynccontextmanager
async def _proxied(url: str, default_port: int) -> AsyncIterator[tuple[TcpProxy, str]]:
    parts = urlsplit(url)
    proxy = TcpProxy(parts.hostname or "127.0.0.1", parts.port or default_port)
    await proxy.start()
    try:
        yield proxy, _via(url, proxy.port)
    finally:
        await proxy.aclose()


async def _status(http: httpx.AsyncClient, gw: GatewayRig, path: str) -> int:
    return (await http.get(f"http://127.0.0.1:{gw.port}{path}")).status_code


async def _served(gw: GatewayRig, drop: uuid.UUID) -> bool:
    """A new player's `sub` gets its snapshot (False: refused or closed, as a dead pooled connection does)."""
    client = await gw.player(drop)
    try:
        await client.send_sub(drop)
        message = await client.wait_for(lambda m: m["type"] in ("snapshot", "error"), within=10)
    except (AssertionError, ConnectionClosed):  # closed (1013) before an answer
        return False
    return bool(message["type"] == "snapshot")


async def test_a_hung_snapshot_read_closes_1013_and_the_pool_heals(clean_db: DbUrls, redis_url: str) -> None:
    """Two sockets subscribe a drop while its snapshot read hangs on a dead pooled connection: both are closed
    1013 (reconnect) within the bound, never left open and silent; then the drop is served again without a
    restart (each timed-out read's connection is thrown away)."""
    async with (
        _proxied(clean_db.readonly, 5432) as (proxy, readonly),
        running_gateway(
            DbUrls(**{**clean_db.__dict__, "readonly": readonly}),
            redis_url,
            gateway_read_timeout_s=1.0,
            gateway_clock_sync_s=600,  # no other read takes the dead connection first
            gateway_probe_s=60,
            gateway_stuck_after_s=120,
        ) as gw,
    ):
        drop, other = await live_drop(gw.db), await live_drop(gw.db)
        first, second = await gw.player(drop), await gw.player(other)
        assert (await first.sub(drop))["type"] == "snapshot"  # the pool has its connection now
        proxy.stall()
        began = time.monotonic()
        await first.send_sub(other)  # its snapshot read takes the dead connection
        gap = time.monotonic() - began
        await second.send_sub(other)  # shares that read (one per drop): the race against the 1 s bound
        codes = [await c.wait_closed(within=10) for c in (first, second)]
        took = time.monotonic() - began
        print(  # noqa: T201
            f"\n[B30] both sockets closed {codes} {took:.1f} s after the sub (bound 1 s); "
            f"the second sub {gap * 1000:.1f} ms after the first"
        )
        assert codes == [1013, 1013]
        assert not [m for c in (first, second) for m in c.messages if m.get("dropId") == str(other)]

        async def healed() -> bool:
            return await _served(gw, other)

        await wait_until(healed, within=30, what="the drop to be served again without a restart")
        source = gw.app.state.source
        assert isinstance(source, DbLiveSource)

        async def cleaned_up() -> (
            bool
        ):  # each abandoned read's cleanup ends (command_timeout): no permit kept
            return source.cleanups_pending == 0

        await wait_until(cleaned_up, within=30, what="the timed-out reads' cleanups to end")


async def test_checks_follow_a_hung_database(clean_db: DbUrls, redis_url: str) -> None:
    """A database that stops answering: `/readyz` 503 at the next probe while `/livez` is still 200 (inside
    the window: no restart); `/livez` 503 once no probe has passed for the window; both 200 again once the
    database answers (no restart)."""
    async with (
        _proxied(clean_db.readonly, 5432) as (proxy, readonly),
        running_gateway(
            DbUrls(**{**clean_db.__dict__, "readonly": readonly}),
            redis_url,
            gateway_read_timeout_s=0.5,
            gateway_clock_sync_s=600,
            gateway_probe_s=0.2,
            gateway_stuck_after_s=4.0,
        ) as gw,
        httpx.AsyncClient() as http,
    ):
        assert (await _status(http, gw, "/readyz"), await _status(http, gw, "/livez")) == (200, 200)
        proxy.stall(new=True)
        began = time.monotonic()

        async def not_ready() -> bool:
            return await _status(http, gw, "/readyz") == 503

        await wait_until(not_ready, within=5, what="/readyz to see the hung database")
        assert await _status(http, gw, "/livez") == 200  # failing for about 0.7 s of the 4 s window
        print(f"\n[B30] /readyz 503 and /livez 200 {time.monotonic() - began:.2f} s after the hang")  # noqa: T201

        async def stuck() -> bool:
            return await _status(http, gw, "/livez") == 503

        await wait_until(stuck, within=20, what="/livez to say stuck")
        proxy.unstall()  # new connections answer again; the frozen ones never will

        async def recovered() -> bool:
            return (await _status(http, gw, "/readyz"), await _status(http, gw, "/livez")) == (200, 200)

        await wait_until(recovered, within=20, what="both checks to pass again")
        drop = await live_drop(gw.db)

        async def served() -> bool:  # a pooled connection still frozen costs one socket a 1013, once
            return await _served(gw, drop)

        await wait_until(served, within=30, what="a drop to be served again without a restart")


async def test_checks_follow_redis_down(clean_db: DbUrls, redis_url: str) -> None:
    """Redis gone for a moment (the ticket store and the feed): `/readyz` 503, `/livez` 200 throughout (a blip
    restarts nothing); both 200 once it is back."""
    async with (
        _proxied(redis_url, 6379) as (proxy, redis_via),
        running_gateway(
            clean_db,
            redis_via,
            live_redis_timeout_ms=200,
            gateway_read_timeout_s=0.5,
            gateway_probe_s=0.2,
            gateway_stuck_after_s=8.0,
        ) as gw,
        httpx.AsyncClient() as http,
    ):
        drop = await live_drop(gw.db)
        assert await _served(gw, drop)
        await proxy.cut()
        began = time.monotonic()

        async def not_ready() -> bool:
            return await _status(http, gw, "/readyz") == 503

        await wait_until(not_ready, within=5, what="/readyz to see Redis down")
        assert await _status(http, gw, "/livez") == 200
        print(f"\n[B30] Redis down: /readyz 503, /livez 200 {time.monotonic() - began:.2f} s in")  # noqa: T201
        await proxy.restore()

        async def recovered() -> bool:
            return (await _status(http, gw, "/readyz"), await _status(http, gw, "/livez")) == (200, 200)

        await wait_until(recovered, within=15, what="both checks to pass again")
        assert await _served(gw, drop)
