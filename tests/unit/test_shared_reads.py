"""B31 (contract 0.13.35, plan AC4, AC6–AC9): the shared reads' table and this process's cache of them. B31a
(contract 0.13.38, plan AC2–AC4): a drop change heard (`DropChanges`) ends the drop reads' copies and the
reads in flight from before it.

The cache runs in front of a stand-in route (`Route`: counts its calls, answers JSON with the call's number)
and is driven as ASGI directly. Its clock is a `Clock` the test moves by hand: no real clock is read and
nothing waits on time (B13a). Concurrency is plain asyncio: tasks yield with `asyncio.sleep(0)` until they are
all waiting.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Iterable
from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from starlette.types import Message, Receive, Scope, Send

from app.modules.public_log.service import shareable
from app.shared.outbox import DROPS_TOPIC
from app.shared.shared_reads import (
    QUERY_MAX,
    SHARED_READS,
    DropChanges,
    SharedReadCache,
    _Entry,
    has_authorization,
    shared_read,
)

Headers = list[tuple[bytes, bytes]]


class Clock:
    """The cache's clock, moved by hand. `wait` is a stand-in for `asyncio.wait_for` on this clock: a waiter's
    bound runs out when the test moves the clock past it (`set`), never on a real timer (B13a)."""

    def __init__(self) -> None:
        self.t = 1_000.0
        self.timers: list[tuple[float, asyncio.Event]] = []
        self.bounds: list[float] = []  # every `within_s` a waiter was given

    def __call__(self) -> float:
        return self.t

    def set(self, t: float) -> None:
        self.t = t
        for deadline, ran_out in self.timers:
            if deadline <= t:
                ran_out.set()

    async def wait(self, waiting: Awaitable[Any], within_s: float) -> Any:
        self.bounds.append(within_s)
        ran_out = asyncio.Event()
        self.timers.append((self.t + within_s, ran_out))
        if within_s <= 0:
            ran_out.set()
        inner = asyncio.ensure_future(waiting)
        timer = asyncio.ensure_future(ran_out.wait())
        done, _ = await asyncio.wait({inner, timer}, return_when=asyncio.FIRST_COMPLETED)
        timer.cancel()
        if inner in done:
            return inner.result()
        inner.cancel()  # what `asyncio.wait_for` does to the shield it was given
        raise TimeoutError


@dataclass
class Route:
    """A stand-in for the router behind the cache."""

    status: int = 200
    extra_headers: Headers = field(default_factory=list)
    body: bytes | None = None
    chunks: int = 1  # the body sent in this many messages
    gate: asyncio.Event | None = None  # every call waits for it
    hold_first: asyncio.Event | None = None  # only the first call waits for it
    hold_second: asyncio.Event | None = None  # only the second call waits for it
    fail_first: bool = False
    calls: int = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.calls += 1
        n = self.calls
        if self.gate is not None:
            await self.gate.wait()
        if n == 1 and self.hold_first is not None:
            await self.hold_first.wait()
        if n == 2 and self.hold_second is not None:
            await self.hold_second.wait()
        if n == 1 and self.fail_first:
            raise RuntimeError("boom")
        body = self.body if self.body is not None else json.dumps({"n": n}).encode()
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            *self.extra_headers,
        ]
        await send({"type": "http.response.start", "status": self.status, "headers": headers})
        step = -(-len(body) // self.chunks) or 1
        parts = [body[i : i + step] for i in range(0, len(body), step)] or [b""]
        for i, part in enumerate(parts):
            await send({"type": "http.response.body", "body": part, "more_body": i < len(parts) - 1})


@dataclass
class Answer:
    status: int
    headers: dict[bytes, bytes]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


async def _no_timeout(waiting: Awaitable[Any], within_s: float) -> Any:
    """The waiters' bound never runs out here (no real timer);
    `test_a_waiter_reads_for_itself_after_the_bound` makes it run out at once."""
    return await waiting


def _cache(
    route: Route,
    clock: Clock,
    max_bytes: int = 1 << 20,
    wait: Any = _no_timeout,
    changes: DropChanges | None = None,
) -> SharedReadCache:
    return SharedReadCache(
        route,
        max_bytes=max_bytes,
        route_path=lambda scope: str(scope["path"]),
        now=clock,
        wait=wait,
        changes=changes,
    )


async def _get(
    cache: SharedReadCache,
    path: str = "/v1/winners",
    *,
    query: bytes = b"",
    headers: Iterable[tuple[bytes, bytes]] = (),
    method: str = "GET",
    outer: Any = None,
) -> Answer:
    scope: Scope = {
        "type": "http",
        "method": method,
        "path": path,
        "root_path": "",
        "query_string": query,
        "headers": list(headers),
    }
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)
        if outer is not None:
            outer(message)

    await cache(scope, receive, send)
    start, rest = sent[0], sent[1:]
    return Answer(start["status"], dict(start["headers"]), b"".join(m.get("body", b"") for m in rest))


async def _all_waiting(tasks: list[asyncio.Task[Any]], route: Route, calls: int) -> None:
    """After 100 turns of the loop (no clock read): the route has `calls` calls and no task has finished."""
    for _ in range(100):
        await asyncio.sleep(0)
    assert route.calls == calls
    assert not any(t.done() for t in tasks)


# ------------------------------------------------------------------ the table (D3)
@pytest.mark.parametrize(
    ("path", "max_age"),
    [
        ("/v1/drops", 5),
        ("/v1/drops/0190d5c2-0000-7000-8000-000000000001", 5),
        ("/v1/drops/by-code/DR-7K2Q9", 5),
        ("/v1/drops/by-code/result", 5),  # the by-code route (a 404), never a result
        ("/v1/drops/0190d5c2-0000-7000-8000-000000000001/result", 30),
        ("/v1/winners", 10),
        ("/v1/polls/current", 30),  # B34a
    ],
)
def test_shared_reads_table(path: str, max_age: int) -> None:
    read = shared_read(path)
    assert read is not None and read.max_age_s == max_age
    assert read.cache_control == (b"cache-control", f"public, max-age=0, s-maxage={max_age}".encode())


@pytest.mark.parametrize(
    "path",
    [
        "/v1/drop",
        "/v1/drops/",
        "/v1/drops/x/share",
        "/v1/drops/x/bids",
        "/v1/drops/x/me",
        "/v1/drops/x/registrations",
        "/v1/drops/by-code/x/y",
        "/v1/drops/x/result/y",
        "/v1/winners/x",
        "/v1/polls",  # B34a: only the current poll
        "/v1/polls/current/x",
        "/v1/polls/x/votes",
        "/v1/me/drops",
        "/v1/public/drops/x/log.csv",
        "/prefix/v1/drops",
        "/v1/config",
    ],
)
def test_other_paths_are_not_shared(path: str) -> None:
    assert shared_read(path) is None


def test_every_shared_read_is_at_most_a_minute() -> None:
    """The contract: N may change without a bump, never above 60."""
    assert all(0 < read.max_age_s <= 60 for read in SHARED_READS)


def test_has_authorization() -> None:
    for name in (b"authorization", b"Authorization", b"AUTHORIZATION"):
        for value in (b"Bearer x", b"", b"Basic Zm9vOmJhcg=="):
            assert has_authorization({"headers": [(b"origin", b"x"), (name, value)]})
    assert not has_authorization({"headers": [(b"origin", b"x")]})
    assert not has_authorization({})


# ------------------------------------------------------------------ D4: a mask or a photo is never shared
def test_shareable() -> None:
    result = {"dropId": "d", "winnerPhoneMask": None, "mine": None, "refundedSantim": None}
    assert shareable(result)
    assert not shareable({**result, "winnerPhoneMask": "+251 9•• ••• •42"})
    item = {"dropId": "d", "winnerPhoneMask": None, "deliveryPhotoUrl": None}
    assert shareable({"items": [item, item], "nextCursor": None})
    assert shareable({"items": [], "nextCursor": None})
    masked = {**item, "winnerPhoneMask": "+251 9•• ••• •42"}
    assert not shareable({"items": [item, masked], "nextCursor": None})
    photo = {**item, "deliveryPhotoUrl": "https://p.example/1.jpg"}
    assert not shareable({"items": [photo], "nextCursor": None})


# ------------------------------------------------------------------ freshness (AC7)
async def test_fresh_for_n_seconds() -> None:
    route, clock = Route(), Clock()
    cache = _cache(route, clock)
    first = await _get(cache)
    assert first.status == 200 and first.json() == {"n": 1} and b"age" not in first.headers
    clock.t = 1_009.999  # /winners: N = 10
    assert (await _get(cache)).json() == {"n": 1}
    clock.t = 1_010.0
    assert (await _get(cache)).json() == {"n": 2}  # stale at N: read again, and kept from now
    assert route.calls == 2
    assert (await _get(cache)).json() == {"n": 2}


async def test_n_follows_the_route() -> None:
    route, clock = Route(), Clock()
    cache = _cache(route, clock)
    result = "/v1/drops/0190d5c2-0000-7000-8000-000000000001/result"
    await _get(cache, "/v1/drops", query=b"status=live")
    await _get(cache, result)
    clock.t = 1_005.0
    assert (await _get(cache, "/v1/drops", query=b"status=live")).json() == {"n": 3}  # N = 5
    clock.t = 1_029.9
    assert (await _get(cache, result)).json() == {"n": 2}  # N = 30
    clock.t = 1_030.0
    assert (await _get(cache, result)).json() == {"n": 4}


async def test_age_on_a_replay() -> None:
    route, clock = Route(), Clock()
    cache = _cache(route, clock)
    await _get(cache)
    clock.t = 1_003.7
    replay = await _get(cache)
    assert replay.headers[b"age"] == b"4"  # rounded up: a cache after this one can't keep it past N
    assert replay.headers[b"content-type"] == b"application/json"
    assert replay.headers[b"content-length"] == str(len(replay.body)).encode()


# ------------------------------------------------------------------ what is never cached (AC9)
@pytest.mark.parametrize(
    ("label", "kwargs", "route"),
    [
        ("HEAD", {"method": "HEAD"}, Route()),
        ("POST", {"method": "POST"}, Route()),
        ("a token", {"headers": [(b"authorization", b"Bearer x")]}, Route()),
        ("an empty Authorization", {"headers": [(b"authorization", b"")]}, Route()),
        ("another path", {"path": "/v1/me/drops"}, Route()),
        ("a drop's bid log", {"path": "/v1/drops/x/bids"}, Route()),
        ("a 404", {}, Route(status=404)),
        ("a 409", {"path": "/v1/drops/x/result"}, Route(status=409)),
        ("a 503", {}, Route(status=503, extra_headers=[(b"retry-after", b"1")])),
        ("a route's no-store (D4)", {}, Route(extra_headers=[(b"cache-control", b"no-store")])),
        ("a route's Cache-Control", {}, Route(extra_headers=[(b"Cache-Control", b"private")])),
    ],
)
async def test_what_is_never_cached(label: str, kwargs: dict[str, Any], route: Route) -> None:
    clock = Clock()
    cache = _cache(route, clock)
    for n in (1, 2):
        answer = await _get(cache, **kwargs)
        assert answer.status == route.status and answer.json() == {"n": n}, label
        assert b"age" not in answer.headers, label
    assert len(cache) == 0 and cache.bytes_held == 0, label


async def test_a_token_request_never_gets_the_cached_body() -> None:
    route, clock = Route(), Clock()
    cache = _cache(route, clock)
    assert (await _get(cache)).json() == {"n": 1}
    assert (await _get(cache, headers=[(b"authorization", b"Bearer x")])).json() == {"n": 2}
    assert (await _get(cache)).json() == {"n": 1}  # the anonymous one is still the first


async def test_query_string_is_part_of_the_key() -> None:
    route, clock = Route(), Clock()
    cache = _cache(route, clock)
    live = await _get(cache, "/v1/drops", query=b"status=live")
    upcoming = await _get(cache, "/v1/drops", query=b"status=upcoming")
    assert (live.json(), upcoming.json()) == ({"n": 1}, {"n": 2})
    assert (await _get(cache, "/v1/drops", query=b"status=live")).json() == {"n": 1}
    assert (await _get(cache, "/v1/drops", query=b"status=upcoming")).json() == {"n": 2}
    assert (await _get(cache, "/v1/drops")).json() == {"n": 3}  # no query: its own key
    assert route.calls == 3 and len(cache) == 3


async def test_kind_is_part_of_the_key() -> None:
    """B33 criterion 2g: a kit page, a product page and an every-drop page are three answers, never one."""
    route, clock = Route(), Clock()
    cache = _cache(route, clock)
    every = await _get(cache, "/v1/drops", query=b"status=upcoming")
    kits = await _get(cache, "/v1/drops", query=b"status=upcoming&kind=kit")
    products = await _get(cache, "/v1/drops", query=b"kind=product&status=upcoming")
    assert (every.json(), kits.json(), products.json()) == ({"n": 1}, {"n": 2}, {"n": 3})
    assert (await _get(cache, "/v1/drops", query=b"kind=kit&status=upcoming")).json() == {"n": 2}
    assert route.calls == 3 and len(cache) == 3


async def test_a_replay_carries_the_server_time_of_its_own_send() -> None:
    """B33 (0.13.41, the server-time rule): the API's header middleware stands outside the cache, as
    `app/entrypoints/api.py` stacks them, so a replay's `X-Server-Time` is stamped when it goes out, never the
    first answer's. The middleware's clock is the test's (moved by hand: B13a)."""
    from app.entrypoints.api import ResponseHeadersMiddleware

    route, clock, stamp = Route(), Clock(), [1_000_000]
    outer = ResponseHeadersMiddleware(_cache(route, clock), now_ms=lambda: stamp[0])
    first = await _get(cast(SharedReadCache, outer))
    stamp[0] += 4_000  # four seconds later, within the copy's N (10 s)
    clock.set(clock.t + 4)
    again = await _get(cast(SharedReadCache, outer))
    assert route.calls == 1 and b"age" in again.headers  # served from the copy
    assert (first.headers[b"x-server-time"], again.headers[b"x-server-time"]) == (b"1000000", b"1004000")


async def test_headers_are_copied_before_they_are_sent_on() -> None:
    """CORS (outside the cache) adds its headers to the start message's own list: the first answer's origin
    must never reach a replay."""
    route, clock = Route(), Clock()
    cache = _cache(route, clock)

    def cors(message: Message) -> None:
        if message["type"] == "http.response.start":
            message["headers"].append((b"access-control-allow-origin", b"https://a.example"))

    first = await _get(cache, outer=cors)
    assert first.headers[b"access-control-allow-origin"] == b"https://a.example"
    replay = await _get(cache)
    assert b"access-control-allow-origin" not in replay.headers
    assert set(replay.headers) == {b"content-type", b"content-length", b"age"}


async def test_a_body_in_several_messages_is_kept_whole() -> None:
    route, clock = Route(body=b'{"items": [], "nextCursor": null}', chunks=4), Clock()
    cache = _cache(route, clock)
    first = await _get(cache)
    assert (await _get(cache)).body == first.body == route.body
    assert route.calls == 1


# ------------------------------------------------------------------ bounded (AC8)
async def test_bounded_by_bytes() -> None:
    """At most `max_bytes` (keys, headers, bodies); least recently used out first."""
    probe = _cache(Route(), Clock())
    await _get(probe, query=b"q=0")
    one = probe.bytes_held  # every key below has the same length and a one-digit call number
    route, clock = Route(), Clock()
    cache = _cache(route, clock, max_bytes=8 * one + one // 2)  # room for 8; an eighth is one entry
    for i in range(8):
        await _get(cache, query=f"q={i}".encode())
    assert len(cache) == 8 and cache.bytes_held == 8 * one
    await _get(cache, query=b"q=0")  # q=0 is now the most recently used, q=1 the least
    assert route.calls == 8
    await _get(cache, query=b"q=8")
    assert len(cache) == 8 and cache.bytes_held <= cache.max_bytes
    assert (await _get(cache, query=b"q=0")).json() == {"n": 1}  # kept
    assert (await _get(cache, query=b"q=1")).json() == {"n": 10}  # evicted: read again
    assert cache.bytes_held <= cache.max_bytes


async def test_a_large_body_is_not_kept() -> None:
    clock = Clock()
    big = Route(body=b"x" * 2_000, chunks=3)
    cache = _cache(big, clock, max_bytes=8 * 1_024)  # an eighth: 1,024 bytes
    for _ in range(2):
        answer = await _get(cache)
        assert answer.status == 200 and answer.body == big.body  # passed on whole all the same
    assert big.calls == 2 and len(cache) == 0 and cache.bytes_held == 0


async def test_an_expired_entry_gives_its_bytes_back() -> None:
    route, clock = Route(), Clock()
    cache = _cache(route, clock)
    await _get(cache)
    held = cache.bytes_held
    clock.t += 10
    await _get(cache)
    assert cache.bytes_held == held and len(cache) == 1


def test_zero_bytes_is_refused() -> None:
    with pytest.raises(ValueError, match="max_bytes"):
        _cache(Route(), Clock(), max_bytes=0)


# ------------------------------------------------------------------ single-flight (AC6)
async def test_a_burst_reads_once() -> None:
    gate = asyncio.Event()
    route, clock = Route(gate=gate), Clock()
    cache = _cache(route, clock)
    tasks = [asyncio.create_task(_get(cache)) for _ in range(20)]
    await _all_waiting(tasks, route, calls=1)
    gate.set()
    answers = await asyncio.gather(*tasks)
    assert route.calls == 1
    assert all(a.status == 200 and a.json() == {"n": 1} for a in answers)
    assert sum(b"age" in a.headers for a in answers) == 19  # the 19 that waited got the replay


async def test_other_keys_do_not_wait() -> None:
    hold = asyncio.Event()
    route, clock = Route(hold_first=hold), Clock()
    cache = _cache(route, clock)
    held = asyncio.create_task(_get(cache, query=b"q=a"))
    await _all_waiting([held], route, calls=1)
    assert (await _get(cache, query=b"q=b")).json() == {"n": 2}
    hold.set()
    assert (await held).json() == {"n": 1}


async def test_waiters_run_after_a_non_200() -> None:
    gate = asyncio.Event()
    route, clock = Route(status=409, gate=gate), Clock()
    cache = _cache(route, clock)
    tasks = [asyncio.create_task(_get(cache, "/v1/drops/x/result")) for _ in range(5)]
    await _all_waiting(tasks, route, calls=1)
    gate.set()
    answers = await asyncio.gather(*tasks)
    assert route.calls == 5 and sorted(a.json()["n"] for a in answers) == [1, 2, 3, 4, 5]
    assert all(a.status == 409 for a in answers) and len(cache) == 0


async def test_waiters_run_after_a_body_that_is_not_shared() -> None:
    gate = asyncio.Event()
    route, clock = Route(gate=gate, extra_headers=[(b"cache-control", b"no-store")]), Clock()
    cache = _cache(route, clock)
    tasks = [asyncio.create_task(_get(cache)) for _ in range(3)]
    await _all_waiting(tasks, route, calls=1)
    gate.set()
    await asyncio.gather(*tasks)
    assert route.calls == 3 and len(cache) == 0


async def test_waiters_run_after_the_leader_raises() -> None:
    gate = asyncio.Event()
    route, clock = Route(gate=gate, fail_first=True), Clock()
    cache = _cache(route, clock)
    tasks = [asyncio.create_task(_get(cache)) for _ in range(4)]
    await _all_waiting(tasks, route, calls=1)
    gate.set()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert isinstance(results[0], RuntimeError)
    rest = [r for r in results[1:] if isinstance(r, Answer)]
    # released, the first waiter reads and keeps its answer; the others find it fresh
    assert [a.json() for a in rest] == [{"n": 2}] * 3 and route.calls == 2
    assert (await _get(cache)).json() == {"n": 2} and route.calls == 2
    assert cache.in_flight == 0


async def test_waiters_run_after_the_leader_is_cancelled() -> None:
    hold = asyncio.Event()  # never set: the first call hangs until it is cancelled
    route, clock = Route(hold_first=hold), Clock()
    cache = _cache(route, clock)
    leader = asyncio.create_task(_get(cache))
    await _all_waiting([leader], route, calls=1)
    waiters = [asyncio.create_task(_get(cache)) for _ in range(3)]
    await _all_waiting([leader, *waiters], route, calls=1)
    leader.cancel()
    answers = await asyncio.gather(*waiters)
    assert leader.cancelled()
    assert [a.json() for a in answers] == [{"n": 2}] * 3 and route.calls == 2
    assert cache.in_flight == 0


async def test_a_waiters_cancel_leaves_the_leader() -> None:
    gate = asyncio.Event()
    route, clock = Route(gate=gate), Clock()
    cache = _cache(route, clock)
    tasks = [asyncio.create_task(_get(cache)) for _ in range(3)]
    await _all_waiting(tasks, route, calls=1)
    tasks[1].cancel()
    await asyncio.sleep(0)
    gate.set()
    first, third = await tasks[0], await tasks[2]
    assert tasks[1].cancelled()
    assert first.json() == third.json() == {"n": 1} and route.calls == 1
    assert len(cache) == 1 and cache.in_flight == 0


# ------------------------------------------------------------------ review fixes (concurrency, security)
async def test_waiters_never_wait_on_the_leaders_own_client() -> None:
    """Security MINOR 1, concurrency MINOR 2: a storable answer is kept and the waiters released before it
    goes on to the leader's client, so a client that doesn't read holds back only itself."""
    route, clock = Route(), Clock()
    cache = _cache(route, clock)
    reading = asyncio.Event()  # the leader's client: its connection takes nothing until this is set

    async def stalled(message: Message) -> None:
        await reading.wait()

    scope: Scope = {
        "type": "http",
        "method": "GET",
        "path": "/v1/winners",
        "query_string": b"",
        "headers": [],
    }

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    leader = asyncio.create_task(cache(scope, receive, stalled))
    await _all_waiting([leader], route, calls=1)
    assert len(cache) == 1 and cache.in_flight == 0  # kept, and off the flights, while that client stalls
    assert (await _get(cache)).json() == {"n": 1}  # served at once
    reading.set()
    await leader
    assert route.calls == 1 and cache.in_flight == 0


async def test_a_waiter_whose_wait_runs_out_takes_over() -> None:
    """Concurrency MAJOR 1: a waiter waits at most its bound (here it runs out at once), then reads and
    leads."""

    async def run_out(waiting: Awaitable[Any], within_s: float) -> Any:
        assert 0 < within_s <= 5.0
        if isinstance(waiting, asyncio.Future):
            waiting.cancel()  # what `asyncio.wait_for` does to the shield it was given
        raise TimeoutError

    hold = asyncio.Event()
    route, clock = Route(hold_first=hold), Clock()
    cache = _cache(route, clock, wait=run_out)
    leader = asyncio.create_task(_get(cache))
    await _all_waiting([leader], route, calls=1)
    assert (await _get(cache)).json() == {"n": 2}  # took over, and kept
    assert (await _get(cache)).json() == {"n": 2}
    hold.set()
    assert (await leader).json() == {"n": 1}  # the shield kept the leader's own read alive
    assert (await _get(cache)).json() == {"n": 2}  # its late answer replaced nothing
    assert route.calls == 2 and cache.in_flight == 0


async def test_a_takeover_is_one_read() -> None:
    """The re-read's MINOR 1: the waiters of a stuck read run out together (one bound from its start); the
    first takes over, the others wait on it: one more read at the takeover, not one per waiter."""
    hold = asyncio.Event()  # the first read hangs (a half-open connection)
    route, clock = Route(hold_first=hold), Clock()
    cache = _cache(route, clock, wait=clock.wait)
    stuck = asyncio.create_task(_get(cache))
    await _all_waiting([stuck], route, calls=1)
    waiters = [asyncio.create_task(_get(cache)) for _ in range(5)]
    await _all_waiting([stuck, *waiters], route, calls=1)
    clock.set(1_000.0 + cache.lead_bound_s)  # every waiter's bound runs out at once
    answers = await asyncio.gather(*waiters)
    assert [a.json() for a in answers] == [{"n": 2}] * 5 and route.calls == 2
    assert cache.in_flight == 0  # the takeover replaced the stuck read's place, then landed
    hold.set()
    assert (await stuck).json() == {"n": 1}
    assert (await _get(cache)).json() == {"n": 2}  # the stuck read's late answer replaced nothing
    assert cache.in_flight == 0 and route.calls == 2


async def test_a_second_stall_ends_the_waiting() -> None:
    """Waiters re-gather once only: when the takeover's read stalls too, each reads for itself (the first
    one's answer is kept, and the rest find it)."""
    first, second = asyncio.Event(), asyncio.Event()
    route, clock = Route(hold_first=first, hold_second=second), Clock()
    cache = _cache(route, clock, wait=clock.wait)
    stuck = asyncio.create_task(_get(cache))
    await _all_waiting([stuck], route, calls=1)
    waiters = [asyncio.create_task(_get(cache)) for _ in range(5)]
    await _all_waiting([stuck, *waiters], route, calls=1)
    clock.set(1_005.0)  # the first bound: one takes over (call 2, held too); four wait on it
    await _all_waiting([stuck, *waiters], route, calls=2)
    clock.set(1_010.0)  # the second bound: the four read for themselves; the first keeps its answer
    answers = await asyncio.gather(*waiters[1:])
    assert [a.json() for a in answers] == [{"n": 3}] * 4 and route.calls == 3
    first.set()
    second.set()
    assert (await waiters[0]).json() == {"n": 2} and (await stuck).json() == {"n": 1}
    assert (await _get(cache)).json() == {"n": 3} and cache.in_flight == 0


async def test_the_bound_is_never_more_than_n() -> None:
    """The re-read's MINOR 3: a bound from the settings above N is cut to N (a drop read: 5 s)."""
    hold = asyncio.Event()
    route, clock = Route(hold_first=hold), Clock()
    cache = SharedReadCache(
        route,
        max_bytes=1 << 20,
        route_path=lambda s: str(s["path"]),
        now=clock,
        lead_bound_s=60,
        wait=clock.wait,
    )
    leader = asyncio.create_task(_get(cache, "/v1/drops", query=b"status=live"))
    await _all_waiting([leader], route, calls=1)
    waiter = asyncio.create_task(_get(cache, "/v1/drops", query=b"status=live"))
    await _all_waiting([leader, waiter], route, calls=1)
    assert clock.bounds == [5.0]
    clock.set(1_005.0)
    assert (await waiter).json() == {"n": 2}  # took over at N, not at 60 s
    hold.set()
    await leader


async def test_a_waiter_never_replays_past_n() -> None:
    """The re-read's MINOR 3: an answer that lands after its N is neither kept nor replayed: the waiter
    reads for itself."""
    hold = asyncio.Event()
    route, clock = Route(hold_first=hold), Clock()
    cache = _cache(route, clock)  # the waiters' bound never runs out here
    leader = asyncio.create_task(_get(cache, "/v1/drops", query=b"status=live"))
    await _all_waiting([leader], route, calls=1)
    waiter = asyncio.create_task(_get(cache, "/v1/drops", query=b"status=live"))
    await _all_waiting([leader, waiter], route, calls=1)
    clock.t = 1_006.0  # the read began at 1,000: its answer is past N = 5 when it lands
    hold.set()
    assert (await leader).json() == {"n": 1}  # its own client gets it
    assert (await waiter).json() == {"n": 2}  # the waiter doesn't
    assert (await _get(cache, "/v1/drops", query=b"status=live")).json() == {"n": 2}


async def test_a_late_read_never_replaces_a_fresher_one() -> None:
    """The re-read's MINOR 2: a stuck read that lands within its N, after the takeover stored a newer answer,
    is not kept over it (`/winners`: N = 10, the bound 5)."""
    hold = asyncio.Event()
    route, clock = Route(hold_first=hold), Clock()
    cache = _cache(route, clock)
    stuck = asyncio.create_task(_get(cache))
    await _all_waiting([stuck], route, calls=1)
    clock.t = 1_005.0
    assert (await _get(cache)).json() == {"n": 2}  # a new request takes over the stuck read
    clock.t = 1_006.0
    hold.set()
    assert (await stuck).json() == {"n": 1}
    replay = await _get(cache)
    assert replay.json() == {"n": 2} and replay.headers[b"age"] == b"1"
    assert route.calls == 2 and cache.in_flight == 0


async def test_the_lead_bound_comes_from_the_settings() -> None:
    cache = SharedReadCache(Route(), max_bytes=1 << 20, route_path=lambda s: "", lead_bound_s=7.5)
    assert cache.lead_bound_s == 7.5
    assert _cache(Route(), Clock()).lead_bound_s == 5.0


async def test_a_200_that_is_not_shared_marks_its_key() -> None:
    """Concurrency MINOR 1: after a 200 that couldn't be kept, the key's requests go straight to the route for
    N seconds (no one waits on another's read); then single-flight again."""
    gate = asyncio.Event()
    route, clock = Route(extra_headers=[(b"cache-control", b"no-store")]), Clock()
    cache = _cache(route, clock)
    await _get(cache)  # a body with a mask (plan D4): not kept, the key marked for 10 s
    route.gate = gate
    tasks = [asyncio.create_task(_get(cache)) for _ in range(3)]
    await _all_waiting(tasks, route, calls=4)  # all three in the route at once: nobody waits
    gate.set()
    await asyncio.gather(*tasks)
    clock.t += 10
    route.extra_headers, gate = [], asyncio.Event()
    route.gate = gate
    tasks = [asyncio.create_task(_get(cache)) for _ in range(3)]
    await _all_waiting(tasks, route, calls=5)  # the mark is over: one leads, two wait
    gate.set()
    answers = await asyncio.gather(*tasks)
    assert [a.json() for a in answers] == [{"n": 5}] * 3 and len(cache) == 1


async def test_an_error_does_not_mark_its_key() -> None:
    """A 409 before the drop ends must not keep the close's burst of 200s from being read once."""
    route, clock = Route(status=409), Clock()
    cache = _cache(route, clock)
    path = "/v1/drops/x/result"
    await _get(cache, path)
    gate = asyncio.Event()
    route.status, route.gate = 200, gate
    tasks = [asyncio.create_task(_get(cache, path)) for _ in range(5)]
    await _all_waiting(tasks, route, calls=2)  # one leads, four wait
    gate.set()
    answers = await asyncio.gather(*tasks)
    assert [a.json() for a in answers] == [{"n": 2}] * 5


@pytest.mark.parametrize(
    "body",
    [
        b'{"winnerPhoneMask":"+251 9.. ... .42"}',
        b'{"items":[{"winnerPhoneMask":null,"deliveryPhotoUrl":"https://p.example/1.jpg"}]}',
        b'{"winningBid":{"phoneMask":"+251 9"}}',
        b'{"msisdn":"251912345642"}',
    ],
)
async def test_a_body_showing_personal_data_is_never_kept(body: bytes) -> None:
    """Security MINOR 2: the tripwire, should a route forget plan D4's `no-store`."""
    route, clock = Route(body=body), Clock()
    cache = _cache(route, clock)
    for _ in range(2):
        assert (await _get(cache)).body == body
    assert route.calls == 2 and len(cache) == 0


async def test_null_personal_fields_are_kept() -> None:
    body = b'{"items":[{"winnerPhoneMask":null,"deliveryPhotoUrl":null}],"nextCursor":null}'
    route, clock = Route(body=body), Clock()
    cache = _cache(route, clock)
    await _get(cache)
    await _get(cache)
    assert route.calls == 1 and len(cache) == 1


@pytest.mark.parametrize(
    ("path", "query", "kept"),
    [
        ("/v1/drops", b"status=live", True),
        ("/v1/drops", b"status=live&cursor=abc", True),
        ("/v1/drops", b"status=upcoming&kind=kit&cursor=abc", True),  # B33: the list's own parameter
        ("/v1/drops", b"status=live&x=1", False),
        ("/v1/winners", b"kind=kit", True),  # B37: the winners' Kits chip
        ("/v1/winners", b"category=PHONE&cursor=abc&q=a", True),  # B37: a category chip
        ("/v1/drops/x", b"kind=kit", False),  # a drop reads no `kind`
        ("/v1/drops", b"status=live&status=upcoming", True),
        ("/v1/winners", b"q=phone&cursor=abc", True),
        ("/v1/winners", b"status=live", False),
        ("/v1/winners", b"utm_source=x", False),
        ("/v1/drops/x", b"", True),
        ("/v1/drops/x", b"cursor=abc", False),
        ("/v1/drops/x/result", b"x", False),
    ],
)
async def test_only_the_routes_own_parameters_are_keys(path: str, query: bytes, kept: bool) -> None:
    """Security NIT 3: a parameter the route doesn't read (junk, a tracker) isn't a key here."""
    route, clock = Route(), Clock()
    cache = _cache(route, clock)
    await _get(cache, path, query=query)
    await _get(cache, path, query=query)
    assert (route.calls, len(cache)) == ((1, 1) if kept else (2, 0))


async def test_a_send_that_raises() -> None:
    """The leader's client goes away mid-answer: the body was whole, so it is kept and served."""
    route, clock = Route(), Clock()
    cache = _cache(route, clock)

    def gone(message: Message) -> None:
        if message["type"] == "http.response.body":
            raise OSError("connection reset")

    with pytest.raises(OSError, match="reset"):
        await _get(cache, outer=gone)
    assert cache.in_flight == 0
    assert (await _get(cache)).json() == {"n": 1} and route.calls == 1


@pytest.mark.parametrize("bodies", [[], [(b"{", True)]])
async def test_a_route_that_stops_early(bodies: list[tuple[bytes, bool]]) -> None:
    """A 200 with no body, or with a body never finished: what was sent goes on, nothing is kept."""

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        for body, more in bodies:
            await send({"type": "http.response.body", "body": body, "more_body": more})

    cache = SharedReadCache(app, max_bytes=1 << 20, route_path=lambda s: str(s["path"]), now=Clock())
    answer = await _get(cache)
    assert answer.status == 200 and answer.body == b"".join(b for b, _ in bodies)
    assert len(cache) == 0 and cache.in_flight == 0


@pytest.mark.parametrize(
    "query",
    [b"q=phone", b"%71=phone", b"q=x&q=phone", b"&&&q=phone", b"q=phone&", b"q=ph%6Fne"],
)
async def test_one_key_for_one_reading_of_the_query(query: bytes) -> None:
    """The re-read's NIT: the key is the query as the route reads it, so spellings of it don't each take an
    entry."""
    route, clock = Route(), Clock()
    cache = _cache(route, clock)
    await _get(cache, query=b"q=phone")
    assert (await _get(cache, query=query)).json() == {"n": 1}
    assert route.calls == 1 and len(cache) == 1


async def test_a_long_query_is_not_a_key() -> None:
    route, clock = Route(), Clock()
    cache = _cache(route, clock)
    query = b"q=" + b"z" * QUERY_MAX
    await _get(cache, query=query)
    await _get(cache, query=query)
    assert route.calls == 2 and len(cache) == 0


async def test_the_marks_have_a_budget() -> None:
    """The unshared marks are bounded beside the entries (an eighth of `max_bytes`), oldest out first."""
    route, clock = Route(extra_headers=[(b"cache-control", b"no-store")]), Clock()
    cache = _cache(route, clock, max_bytes=8 * 1_024)  # marks: 1,024 bytes, a few keys
    for i in range(50):
        await _get(cache, query=f"q={i:02d}".encode())
    assert 0 < cache.marks_bytes <= cache.marks_max
    route.extra_headers, gate = [], asyncio.Event()
    route.gate = gate
    tasks = [asyncio.create_task(_get(cache, query=b"q=00")) for _ in range(3)]
    await _all_waiting(tasks, route, calls=51)  # q=00's mark was evicted: one leads, two wait
    gate.set()
    await asyncio.gather(*tasks)


# ------------------------------------------------------------------ B31a: a drop change ends the drop copies
DROP = "/v1/drops/0190d5c2-0000-7000-8000-000000000001"
DROP_READS = (("/v1/drops", b"status=upcoming"), ("/v1/drops/by-code/DR-7K2Q9", b""), (DROP, b""))
OTHER_READS = ((DROP + "/result", b""), ("/v1/winners", b""))


def _heard(changes: DropChanges) -> None:
    """A message on the `drops` channel, as the feed hands it over."""
    changes.on_message(DROPS_TOPIC, b'{"type":"drop.rescheduled","dropId":"x"}')


def test_the_drop_state_reads() -> None:
    """The lists, by-code and a drop show a drop's status and start; a result and `/winners` keep their N."""
    assert {r.operation for r in SHARED_READS if r.drop_state} == {
        "`GET /drops`",
        "`GET /drops/by-code/{code}`",
        "`GET /drops/{dropId}`",
    }


def test_drop_changes_count_only_the_drops_channel() -> None:
    changes = DropChanges()
    assert (changes.seen, changes.hearing) == (0, False)
    changes.on_up()  # the first confirmed subscription counts too
    assert (changes.seen, changes.hearing) == (1, True)
    changes.on_message("drop:0190d5c2-0000-7000-8000-000000000001", b'{"type":"bid"}')  # never subscribed
    assert changes.seen == 1
    _heard(changes)
    assert changes.seen == 2
    changes.on_down()
    assert (changes.seen, changes.hearing) == (2, False)


async def test_a_drop_change_ends_every_drop_copy() -> None:
    """Every drop-state copy goes (plan D2), whatever drop changed; a result and `/winners` stay. The clock
    never moves: only the change ends a copy, and the copy read after it is kept (its stamp is current)."""
    route, clock, changes = Route(), Clock(), DropChanges()
    cache = _cache(route, clock, changes=changes)
    reads = DROP_READS + OTHER_READS
    first = [(await _get(cache, path, query=query)).json()["n"] for path, query in reads]
    assert first == [1, 2, 3, 4, 5]
    for path, query in reads:
        assert b"age" in (await _get(cache, path, query=query)).headers, path
    _heard(changes)
    after = [await _get(cache, path, query=query) for path, query in reads]
    assert [a.json()["n"] for a in after] == [6, 7, 8, 4, 5]
    assert [b"age" in a.headers for a in after] == [False, False, False, True, True]
    for path, query in DROP_READS:  # kept again, on the same clock reading
        replay = await _get(cache, path, query=query)
        assert b"age" in replay.headers and replay.json()["n"] >= 6, path
    assert route.calls == 8


async def test_a_read_in_flight_across_a_drop_change_is_never_kept_or_replayed() -> None:
    """AC2: the leader's own client gets its answer (a read that raced the change, as without the cache); its
    waiter never replays it, and it is never kept: the waiter's own read, made after the change, is."""
    hold = asyncio.Event()
    route, clock, changes = Route(hold_first=hold), Clock(), DropChanges()
    cache = _cache(route, clock, changes=changes)
    leader = asyncio.create_task(_get(cache, DROP))
    await _all_waiting([leader], route, calls=1)
    waiter = asyncio.create_task(_get(cache, DROP))
    await _all_waiting([leader, waiter], route, calls=1)
    _heard(changes)
    hold.set()
    assert (await leader).json() == {"n": 1}
    assert (await waiter).json() == {"n": 2}
    replay = await _get(cache, DROP)
    assert replay.json() == {"n": 2} and b"age" in replay.headers
    assert route.calls == 2 and cache.in_flight == 0


async def test_a_request_after_a_drop_change_never_joins_an_older_read() -> None:
    """A request after the change leads its own read at once; the older read, landing later, replaces
    nothing."""
    hold = asyncio.Event()
    route, clock, changes = Route(hold_first=hold), Clock(), DropChanges()
    cache = _cache(route, clock, changes=changes)
    stuck = asyncio.create_task(_get(cache, "/v1/drops", query=b"status=live"))
    await _all_waiting([stuck], route, calls=1)
    _heard(changes)
    after = asyncio.create_task(_get(cache, "/v1/drops", query=b"status=live"))
    for _ in range(100):  # turns of the loop, no clock: a request that joined the older read would still wait
        await asyncio.sleep(0)
    assert after.done(), "the request after the change joined the read from before it"
    assert after.result().json() == {"n": 2}
    hold.set()
    assert (await stuck).json() == {"n": 1}
    replay = await _get(cache, "/v1/drops", query=b"status=live")
    assert replay.json() == {"n": 2} and b"age" in replay.headers
    assert route.calls == 2 and cache.in_flight == 0


async def test_a_waiter_never_replays_an_entry_from_before_a_change() -> None:
    """The change is heard after the leader kept its answer and released its waiters, before they run: they
    don't replay it, and the entry is gone."""
    hold = asyncio.Event()
    route, clock, changes = Route(hold_first=hold), Clock(), DropChanges()
    cache = _cache(route, clock, changes=changes)

    def heard_on_the_way_out(message: Message) -> None:
        if message["type"] == "http.response.start":  # the waiters were released just before
            _heard(changes)

    leader = asyncio.create_task(_get(cache, DROP, outer=heard_on_the_way_out))
    await _all_waiting([leader], route, calls=1)
    waiters = [asyncio.create_task(_get(cache, DROP)) for _ in range(3)]
    await _all_waiting([leader, *waiters], route, calls=1)
    hold.set()
    assert (await leader).json() == {"n": 1}
    assert [a.json() for a in await asyncio.gather(*waiters)] == [{"n": 2}] * 3  # re-gathered: one read
    assert (await _get(cache, DROP)).json() == {"n": 2} and route.calls == 2


async def test_a_change_never_touches_a_read_that_isnt_a_drop_read() -> None:
    """A `/winners` read in flight across a change is still shared and kept."""
    hold = asyncio.Event()
    route, clock, changes = Route(hold_first=hold), Clock(), DropChanges()
    cache = _cache(route, clock, changes=changes)
    leader = asyncio.create_task(_get(cache))
    await _all_waiting([leader], route, calls=1)
    waiter = asyncio.create_task(_get(cache))
    await _all_waiting([leader, waiter], route, calls=1)
    _heard(changes)
    hold.set()
    assert (await leader).json() == (await waiter).json() == {"n": 1}
    assert b"age" in (await _get(cache)).headers and route.calls == 1


async def test_down_keeps_the_bound_and_up_ends_every_drop_copy() -> None:
    """AC4 (plan D4): while no subscription stands a copy lasts its N, as before B31a; a new confirmed
    subscription ends every drop copy, whatever its age (what was published meanwhile is lost)."""
    route, clock, changes = Route(), Clock(), DropChanges()
    cache = _cache(route, clock, changes=changes)
    changes.on_up()
    assert (await _get(cache, DROP)).json() == {"n": 1}
    await _get(cache)  # `/winners`: n = 2
    changes.on_down()
    clock.t = 1_004.9
    replay = await _get(cache, DROP)
    assert replay.json() == {"n": 1} and b"age" in replay.headers
    clock.t = 1_005.0
    assert (await _get(cache, DROP)).json() == {"n": 3}
    changes.on_up()
    fresh = await _get(cache, DROP)
    assert fresh.json() == {"n": 4} and b"age" not in fresh.headers
    assert b"age" in (await _get(cache)).headers  # `/winners` keeps its N


async def test_the_waiters_of_a_read_from_before_a_change_regather() -> None:
    """Concurrency review NIT 2: released empty, they don't each read: the first leads anew, the others wait
    on it (one read more for the change, not one per waiter)."""
    hold = asyncio.Event()
    route, clock, changes = Route(hold_first=hold), Clock(), DropChanges()
    cache = _cache(route, clock, changes=changes)
    leader = asyncio.create_task(_get(cache, DROP))
    await _all_waiting([leader], route, calls=1)
    waiters = [asyncio.create_task(_get(cache, DROP)) for _ in range(5)]
    await _all_waiting([leader, *waiters], route, calls=1)
    _heard(changes)
    hold.set()
    assert (await leader).json() == {"n": 1}
    answers = await asyncio.gather(*waiters)
    assert [a.json() for a in answers] == [{"n": 2}] * 5 and route.calls == 2
    assert sum(b"age" in a.headers for a in answers) == 4  # one led, four replayed its answer
    assert cache.in_flight == 0


async def test_a_takeover_from_before_a_change_holds_no_one() -> None:
    """Concurrency review MINOR 3: the stuck read's waiters run out together; the first takes over, and a
    change is heard as its read starts. The next one doesn't wait on that takeover (from before the change):
    it leads anew, and the takeover's answer is never kept."""
    hold_first, hold_second = asyncio.Event(), asyncio.Event()
    route, clock, changes = Route(hold_first=hold_first, hold_second=hold_second), Clock(), DropChanges()

    async def heard_as_the_takeover_starts(scope: Scope, receive: Receive, send: Send) -> None:
        if route.calls == 1:  # this is the second call: the takeover, stamped before the change
            _heard(changes)
        await route(scope, receive, send)

    cache = SharedReadCache(
        heard_as_the_takeover_starts,
        max_bytes=1 << 20,
        route_path=lambda scope: str(scope["path"]),
        now=clock,
        wait=clock.wait,
        changes=changes,
    )
    stuck = asyncio.create_task(_get(cache, DROP))
    await _all_waiting([stuck], route, calls=1)
    waiters = [asyncio.create_task(_get(cache, DROP)) for _ in range(3)]
    await _all_waiting([stuck, *waiters], route, calls=1)
    clock.set(1_000.0 + cache.lead_bound_s)  # every waiter's bound runs out at once
    for _ in range(100):
        await asyncio.sleep(0)
    assert route.calls == 3  # the stuck read, the takeover from before the change, one read after it
    hold_second.set()
    hold_first.set()
    assert sorted(a.json()["n"] for a in await asyncio.gather(*waiters)) == [2, 3, 3]
    assert (await stuck).json() == {"n": 1}
    replay = await _get(cache, DROP)
    assert replay.json() == {"n": 3} and b"age" in replay.headers
    assert route.calls == 3 and cache.in_flight == 0


async def test_a_waiters_own_read_from_before_a_change_is_not_kept() -> None:
    """Concurrency review MINOR 3: the leader fails, so its waiter reads for itself (no flight); a change
    heard during that read: its client gets the answer, the cache keeps nothing."""
    first, second = asyncio.Event(), asyncio.Event()
    route = Route(hold_first=first, hold_second=second, fail_first=True)
    clock, changes = Clock(), DropChanges()
    cache = _cache(route, clock, changes=changes)
    leader = asyncio.create_task(_get(cache, DROP))
    await _all_waiting([leader], route, calls=1)
    waiter = asyncio.create_task(_get(cache, DROP))
    await _all_waiting([leader, waiter], route, calls=1)
    first.set()
    await _all_waiting([waiter], route, calls=2)  # the waiter's own read, held
    with pytest.raises(RuntimeError):
        await leader
    _heard(changes)
    second.set()
    assert (await waiter).json() == {"n": 2}
    fresh = await _get(cache, DROP)
    assert fresh.json() == {"n": 3} and b"age" not in fresh.headers


def test_store_replaces_a_stale_entry_whatever_its_age() -> None:
    """Concurrency review MINOR 1: `_store`'s B31a rule is defensive (through `__call__` the `_fresh` before
    a read always drops a stale entry first), so it is called directly: a current entry replaces a stale one
    even when it started earlier (a clock that didn't move, or one read's stamp older than its start)."""
    changes = DropChanges()
    cache = _cache(Route(), Clock(), changes=changes)
    key = (DROP, b"")
    cache._store(key, _Entry((), b"old", 1_000.0, 1_005.0, 800, changes.seen))
    _heard(changes)
    cache._store(key, _Entry((), b"new", 999.0, 1_004.0, 800, changes.seen))
    assert cache._entries[key].body == b"new" and cache.bytes_held == 800
    cache._store(key, _Entry((), b"late", 998.0, 1_003.0, 800, changes.seen))  # B31's rule still holds
    assert cache._entries[key].body == b"new"
