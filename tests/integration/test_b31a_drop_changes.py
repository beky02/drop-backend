"""B31a (contract 0.13.38, plan AC1, AC3, AC4): an admin's or the engine's change to a drop ends the API's
shared copies of the drop reads, across processes, as in `make dev`: the API with its own `RedisFeed` on the
`drops` channel, the engine's leader loops (`running_engine`: its relay, its starter and its closer) and real
Redis. The admin changes go through the admin routes (the admin surface's code), the start and the close are
the engine's own.

The cache's clock is the test's (`Clock`, moved by hand: B13a), so no copy ends by itself: a fresh answer
after a change can only come from its eviction. `Heard.settle` waits (a sleep-paced poll) until every outbox
row is published and the API has heard every `drops` row published since its first subscription, so each
step reads after its change was heard, never by luck."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.hashchain import iso_ms
from app.modules.live.interface import FeedHandler, RedisFeed
from app.shared.db import db_now_ms, tx
from app.shared.shared_reads import DropChanges, SharedReadCache
from tests._api import ApiRig
from tests._bidders import live_drop, make_bidders, post_bid
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._engine import running_engine
from tests._keys import KeySet
from tests._public_log import LONG, log_rig
from tests._tcp_proxy import TcpProxy

pytestmark = pytest.mark.slow
POLL_S = 0.02
POLL_TURNS = 750  # 15 s of sleep-paced polls: the relay's 20 ms idle poll and a Redis message take far less
UPCOMING, LIVE, RESULTS = "/v1/drops?status=upcoming", "/v1/drops?status=live", "/v1/drops?status=results"


class Clock:
    def __init__(self) -> None:
        self.t = 1_000.0

    def __call__(self) -> float:
        return self.t


class WatchedFeed:
    """The app's `RedisFeed`, counting its confirmed subscriptions (`on_up`) on the way to the app's
    handler."""

    def __init__(self, inner: RedisFeed) -> None:
        self.inner = inner
        self.ups = 0
        self._handler: FeedHandler | None = None

    @property
    def up(self) -> bool:
        return self.inner.up

    def start(self, handler: FeedHandler) -> None:
        self._handler = handler
        self.inner.start(self)

    async def stop(self) -> None:
        await self.inner.stop()

    async def subscribe(self, channel: str) -> None:
        await self.inner.subscribe(channel)

    async def unsubscribe(self, channel: str) -> None:  # pragma: no cover - the app never unsubscribes
        await self.inner.unsubscribe(channel)

    def on_message(self, channel: str, data: bytes) -> None:
        assert self._handler is not None
        self._handler.on_message(channel, data)

    def on_up(self) -> None:
        assert self._handler is not None
        self.ups += 1
        self._handler.on_up()

    def on_down(self) -> None:
        assert self._handler is not None
        self._handler.on_down()


async def _poll(what: str, done: Callable[[], bool]) -> None:
    for _ in range(POLL_TURNS):
        if done():
            return
        await asyncio.sleep(POLL_S)
    raise AssertionError(f"never: {what}")


async def _outbox(engine: AsyncEngine) -> tuple[int, int]:
    """(unpublished rows, published `drops` rows)."""
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT count(*) FILTER (WHERE published_at IS NULL) AS waiting, "
                    "count(*) FILTER (WHERE topic = 'drops' AND published_at IS NOT NULL) AS drops "
                    "FROM outbox"
                )
            )
        ).one()
    return int(row.waiting), int(row.drops)


async def _drops_events(engine: AsyncEngine, drop: uuid.UUID | str) -> list[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT payload FROM outbox WHERE topic = 'drops' AND payload->>'dropId' = :d ORDER BY id"),
            {"d": str(drop)},
        )
        return [str(r.payload["type"]) for r in rows]


async def _until_status(engine: AsyncEngine, drop: uuid.UUID, status: str) -> None:
    """The engine's own start or close (sleep-paced)."""
    for _ in range(POLL_TURNS):
        async with engine.connect() as conn:
            now = (
                await conn.execute(text("SELECT status FROM drops WHERE id = :d"), {"d": drop})
            ).scalar_one()
        if now == status:
            return
        await asyncio.sleep(POLL_S)
    raise AssertionError(f"the engine never made the drop {status}")


@dataclass
class Heard:
    api: ApiRig
    changes: DropChanges
    feed: WatchedFeed
    clock: Clock
    base: int  # `drops` rows published before the first subscription

    async def get(self, url: str) -> httpx.Response:
        resp = await self.api.client.get(url)  # anonymous: a shared read
        assert resp.status_code == 200, (url, resp.text)
        return resp

    async def settle(self) -> None:
        """Every outbox row published, and every `drops` row published since the first subscription heard
        (one message each, plus one count per confirmed subscription)."""
        seen: tuple[int, int, int] = (0, 0, 0)
        for _ in range(POLL_TURNS):
            waiting, drops = await _outbox(self.api.engine)
            seen = (waiting, self.changes.seen, self.feed.ups + drops - self.base)
            if waiting == 0 and seen[1] == seen[2]:
                return
            await asyncio.sleep(POLL_S)
        raise AssertionError(f"not settled: (unpublished, heard, expected) = {seen}")

    async def copies(self, urls: tuple[str, ...]) -> list[httpx.Response]:
        """Each read once (stored, or replayed), then each once more: a replay."""
        first = [await self.get(url) for url in urls]
        for url in urls:
            assert "age" in (await self.get(url)).headers, url
        return first


def _fresh(resp: httpx.Response) -> dict[str, Any]:
    assert "age" not in resp.headers, resp.request.url  # not a copy: the database's answer
    assert resp.headers["cache-control"] == "public, max-age=0, s-maxage=5"
    body: dict[str, Any] = resp.json()
    return body


def _item(body: dict[str, Any], drop: uuid.UUID | str) -> dict[str, Any] | None:
    if "items" not in body:
        return body if body["id"] == str(drop) else None
    return next((i for i in body["items"] if i["id"] == str(drop)), None)


def _urls(drop: uuid.UUID | str, code: str, *lists: str) -> tuple[str, ...]:
    return (f"/v1/drops/{drop}", f"/v1/drops/by-code/{code}", *lists)


@asynccontextmanager
async def _heard(clean_db: DbUrls, keys: KeySet, redis_url: str, feed_url: str) -> AsyncIterator[Heard]:
    clock, apps = Clock(), cast(list[FastAPI], [])

    def hook(app: FastAPI) -> None:
        apps.append(app)
        (cache,) = [m for m in app.user_middleware if cast(object, m.cls) is SharedReadCache]
        cache.kwargs["now"] = clock

    feed = WatchedFeed(RedisFeed(feed_url))
    async with log_rig(
        clean_db, keys, redis_url, public_read_cache_bytes=1 << 20, app_hook=hook, drop_feed=feed
    ) as api:
        changes = apps[0].state.drop_changes
        assert isinstance(changes, DropChanges)
        await _poll("the first subscription", lambda: changes.hearing)
        yield Heard(api, changes, feed, clock, (await _outbox(api.engine))[1])


@pytest.fixture
async def heard(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[Heard]:
    async with _heard(clean_db, telebirr_keys, redis_url, redis_url) as rig:
        yield rig


# ------------------------------------------------------------------ AC1: the admin's changes
async def test_a_publish_and_a_postpone_end_the_copies(
    heard: Heard, clean_db: DbUrls, redis_url: str
) -> None:
    api = heard.api
    async with running_engine(clean_db, redis_url):
        await heard.settle()
        draft = await api.create_drop()
        drop = draft["id"]
        (empty,) = await heard.copies((UPCOMING,))
        assert _item(empty.json(), drop) is None  # a DRAFT is never listed
        await api.publish(drop)
        await heard.settle()
        assert _item(_fresh(await heard.get(UPCOMING)), drop) is not None  # listed at once, not after N

        detail = (await heard.get(f"/v1/drops/{drop}")).json()
        start = datetime.fromisoformat(detail["startAt"])
        urls = _urls(drop, detail["code"], UPCOMING)
        for resp in await heard.copies(urls):
            item = _item(resp.json(), drop)
            assert item is not None and item["postponedFromStartAt"] is None
        await api.two_admin_postpone(drop, start + timedelta(days=1))
        await heard.settle()
        for url in urls:
            item = _item(_fresh(await heard.get(url)), drop)
            assert item is not None, url
            assert item["startAt"] == iso_ms(start + timedelta(days=1)), url
            assert item["postponedFromStartAt"] == iso_ms(start), url
            assert item["status"] == "SCHEDULED" and item["joinOpen"] is True, url
    assert await _drops_events(api.engine, drop) == ["drop.published", "drop.rescheduled"]


async def test_a_cancel_ends_the_copies(heard: Heard, clean_db: DbUrls, redis_url: str) -> None:
    api = heard.api
    drop = await api.scheduled_drop()
    async with running_engine(clean_db, redis_url):
        await heard.settle()
        code = (await heard.get(f"/v1/drops/{drop}")).json()["code"]
        urls = _urls(drop, code, UPCOMING, RESULTS)
        before = await heard.copies(urls)
        assert [_item(r.json(), drop) is not None for r in before] == [True, True, True, False]
        await api.two_admins(drop, "cancel", reason="the supplier could not deliver")
        await heard.settle()
        after = [_fresh(await heard.get(url)) for url in urls]
    assert [_item(body, drop) is not None for body in after] == [True, True, False, True]
    for body in (after[0], after[1], after[3]):
        item = _item(body, drop)
        assert item is not None and item["status"] == "CANCELLED" and item["joinOpen"] is False
    assert await _drops_events(api.engine, drop) == ["drop.published", "drop.cancelled"]


async def test_a_pause_and_a_resume_end_the_copies_and_a_bid_does_not(
    heard: Heard, clean_db: DbUrls, redis_url: str
) -> None:
    """AC3: a bid writes nothing on `drops`, so the LIVE drop's copy stays shared after it (the settle waits
    for every `drops` row published to be heard: the bid's own rows are published and none of them is
    one)."""
    api = heard.api
    drop = await live_drop(api.engine, phases=LONG, deadline_in=timedelta(minutes=10))
    (bidder,) = await make_bidders(api.engine, api.jwt_keys, api.settings, drop, 1)
    async with running_engine(clean_db, redis_url):
        await heard.settle()
        code = (await heard.get(f"/v1/drops/{drop}")).json()["code"]
        urls = _urls(drop, code, LIVE)
        before = await heard.copies(urls)
        assert (await post_bid(api.client, bidder, drop, 1)).status_code == 201
        await heard.settle()
        for url, old in zip(urls, before, strict=True):
            replay = await heard.get(url)
            assert "age" in replay.headers and replay.json() == old.json(), url  # still the copy

        await api.two_admins(drop, "pause")
        await heard.settle()
        for url in urls:
            item = _item(_fresh(await heard.get(url)), drop)
            assert item is not None and item["status"] == "PAUSED" and item["joinOpen"] is False, url
        await heard.copies(urls)
        await api.two_admins(drop, "resume", reason="the stream is back")
        await heard.settle()
        for url in urls:
            item = _item(_fresh(await heard.get(url)), drop)
            assert item is not None and item["status"] == "LIVE" and item["joinOpen"] is True, url
    assert await _drops_events(api.engine, drop) == ["drop.paused", "drop.resumed"]


# ------------------------------------------------------------------ AC1: the engine's changes
async def test_the_engine_start_ends_the_copies(heard: Heard, clean_db: DbUrls, redis_url: str) -> None:
    """The copies are made before the engine runs, so its start (due at once) can only come after them: no
    race with a clock."""
    api = heard.api
    async with tx(api.engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn), start_at=await db_now_ms(conn))
    await heard.settle()
    code = (await heard.get(f"/v1/drops/{drop}")).json()["code"]
    urls = _urls(drop, code, UPCOMING, LIVE)
    before = await heard.copies(urls)
    assert [_item(r.json(), drop) is not None for r in before] == [True, True, True, False]
    assert before[0].json()["status"] == "SCHEDULED"
    async with running_engine(clean_db, redis_url):
        await _until_status(api.engine, drop, "LIVE")
        await heard.settle()
        after = [_fresh(await heard.get(url)) for url in urls]
    assert [_item(body, drop) is not None for body in after] == [True, True, False, True]
    for body in (after[0], after[1], after[3]):
        item = _item(body, drop)
        assert item is not None and item["status"] == "LIVE" and item["deadlineAt"] is not None
    assert await _drops_events(api.engine, drop) == ["drop.started"]


async def test_the_engine_close_ends_the_copies(heard: Heard, clean_db: DbUrls, redis_url: str) -> None:
    """As the start: the copies first, then the deadline moved to now (setup), then the engine's close."""
    api = heard.api
    drop = await live_drop(api.engine, phases=((0, 1),))
    await heard.settle()
    code = (await heard.get(f"/v1/drops/{drop}")).json()["code"]
    urls = _urls(drop, code, LIVE, RESULTS)
    before = await heard.copies(urls)
    assert [_item(r.json(), drop) is not None for r in before] == [True, True, True, False]
    async with tx(api.engine) as conn:
        await conn.execute(
            text(
                "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) WHERE id = :d"
            ),
            {"d": drop},
        )
    async with running_engine(clean_db, redis_url):
        await _until_status(api.engine, drop, "NO_WINNER")
        await heard.settle()
        after = [_fresh(await heard.get(url)) for url in urls]
    assert [_item(body, drop) is not None for body in after] == [True, True, False, True]
    for body in (after[0], after[1], after[3]):
        item = _item(body, drop)
        assert item is not None and item["status"] == "NO_WINNER" and item["joinOpen"] is False
    assert await _drops_events(api.engine, drop) == ["drop.closed"]


# ------------------------------------------------------------------ AC4: no subscription
async def test_a_lost_subscription_keeps_the_bound_and_a_new_one_ends_every_copy(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> None:
    """Plan D4. The API's feed goes through a proxy the test cuts: a change it can't hear leaves the copy for
    its N (as before B31a); a new confirmed subscription ends every drop copy, whatever its age."""
    target = urlsplit(redis_url)
    proxy = TcpProxy(target.hostname or "127.0.0.1", target.port or 6379)
    await proxy.start()
    try:
        async with _heard(clean_db, telebirr_keys, redis_url, f"redis://127.0.0.1:{proxy.port}/0") as heard:
            api = heard.api
            first, second = await api.scheduled_drop(), await api.scheduled_drop()
            async with running_engine(clean_db, redis_url):
                await heard.settle()
                await heard.copies((f"/v1/drops/{first}",))
                await proxy.cut()
                await _poll("the feed down", lambda: not heard.changes.hearing)
                await api.two_admins(first, "cancel", reason="the supplier could not deliver")
                await _settled_outbox(api.engine)
                copy = await heard.get(f"/v1/drops/{first}")  # unheard: the copy, within its N
                assert "age" in copy.headers and copy.json()["status"] == "SCHEDULED"
                heard.clock.t = 1_005.0  # N after it was stored: the bound holds
                assert _fresh(await heard.get(f"/v1/drops/{first}"))["status"] == "CANCELLED"

                urls = (f"/v1/drops/{second}", UPCOMING)
                await heard.copies(urls)  # stored at 1,005
                await api.two_admins(second, "cancel", reason="the supplier could not deliver")
                await _settled_outbox(api.engine)
                assert (await heard.get(urls[0])).json()["status"] == "SCHEDULED"  # still unheard
                ups = heard.feed.ups
                await proxy.restore()
                await _poll("a new subscription", lambda: heard.feed.ups > ups)
                detail, page = [_fresh(await heard.get(url)) for url in urls]  # within N, yet gone
                assert detail["status"] == "CANCELLED" and _item(page, second) is None
    finally:
        await proxy.aclose()


async def _settled_outbox(engine: AsyncEngine) -> None:
    for _ in range(POLL_TURNS):
        if (await _outbox(engine))[0] == 0:
            return
        await asyncio.sleep(POLL_S)
    raise AssertionError("the relay never published the outbox")
