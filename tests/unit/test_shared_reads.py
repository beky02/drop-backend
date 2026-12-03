"""B31 (contract 0.13.35, plan AC4, AC6–AC9): the shared reads' table and this process's cache of them.

The cache runs in front of a stand-in route (`Route`: counts its calls, answers JSON with the call's number)
and is driven as ASGI directly. Its clock is a `Clock` the test moves by hand: no real clock is read and
nothing waits on time (B13a). Concurrency is plain asyncio: tasks yield with `asyncio.sleep(0)` until they are
all waiting.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import pytest
from starlette.types import Message, Receive, Scope, Send

from app.modules.public_log.service import shareable
from app.shared.shared_reads import SHARED_READS, SharedReadCache, has_authorization, shared_read

Headers = list[tuple[bytes, bytes]]


class Clock:
    def __init__(self) -> None:
        self.t = 1_000.0

    def __call__(self) -> float:
        return self.t


@dataclass
class Route:
    """A stand-in for the router behind the cache."""

    status: int = 200
    extra_headers: Headers = field(default_factory=list)
    body: bytes | None = None
    chunks: int = 1  # the body sent in this many messages
    gate: asyncio.Event | None = None  # every call waits for it
    hold_first: asyncio.Event | None = None  # only the first call waits for it
    fail_first: bool = False
    calls: int = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.calls += 1
        n = self.calls
        if self.gate is not None:
            await self.gate.wait()
        if n == 1 and self.hold_first is not None:
            await self.hold_first.wait()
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


def _cache(route: Route, clock: Clock, max_bytes: int = 1 << 20) -> SharedReadCache:
    return SharedReadCache(route, max_bytes=max_bytes, route_path=lambda scope: str(scope["path"]), now=clock)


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
    """Yields to the loop until the route has `calls` calls and every task is parked (no clock read)."""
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
    clock.t += 9.999  # /winners: N = 10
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
    clock.t += 5
    assert (await _get(cache, "/v1/drops", query=b"status=live")).json() == {"n": 3}  # N = 5
    clock.t += 24.9
    assert (await _get(cache, result)).json() == {"n": 2}  # N = 30
    clock.t += 0.1
    assert (await _get(cache, result)).json() == {"n": 4}


async def test_age_on_a_replay() -> None:
    route, clock = Route(), Clock()
    cache = _cache(route, clock)
    await _get(cache)
    clock.t += 3.7
    replay = await _get(cache)
    assert replay.headers[b"age"] == b"3"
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
    assert len(rest) == 3 and route.calls == 4  # each waiter read for itself
    assert (await _get(cache)).json()["n"] in {2, 3, 4}  # and one of them was kept
    assert route.calls == 4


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
    assert all(a.status == 200 for a in answers) and route.calls == 4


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
    assert len(cache) == 1
