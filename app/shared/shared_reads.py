"""The shared public reads (B31, contract 0.13.35): one table, the header, and this process's cache of them.

The anonymous 200s of the drop lists, a drop (by id or by code), the winners list and an ended drop's result
are the same for everyone. `app/entrypoints/api.py` `_cache_headers` sends them `Cache-Control: public,
max-age=0, s-maxage=N` with `Vary: Authorization, Origin`, N per route from `SHARED_READS`. No shared cache
stands in front of the API (plan D2), so `SharedReadCache` keeps each such body here for its N seconds: a
burst of the same read (the close's result reads, a tab's list) costs one database read per key per N seconds.

"Anonymous" is the auth dependency's own test (`auth.deps.optional_user`): no Authorization header at all. A
request with one is never answered from the cache and its answer never stored: with a token the drop reads
carry `isRegistered` and the result `mine` and `refundedSantim`. A route that answers with a `Cache-Control`
of its own (a body that shows a winner's mask or photo, plan D4) is never stored either, and the API keeps its
`no-store`.

The cache is an ASGI middleware inside the guards, CORS, the response headers and the request id, so a refused
path never reaches it and each answer it replays gets its own CORS origin, `X-Server-Time`, `X-Request-ID` and
`Cache-Control` on the way out. Only the unhandled-error middleware is inside it: a route that raises reaches
it as a 500, never kept. Only GET. Fresh for N seconds from the first request's start; a replay carries `Age`.
Concurrent misses of one key wait for the first request (single-flight); when it ends without a storable
answer, raises or is cancelled, they each run on their own. Bounded: at most `max_bytes` of keys, headers and
bodies (least recently used out first), and a body over an eighth of that isn't kept. No clock is read but the
one passed in (monotonic seconds by default).
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

Header = tuple[bytes, bytes]


@dataclass(frozen=True, slots=True)
class SharedRead:
    operation: str  # as the contract's `Cache-Control` rule names it
    pattern: re.Pattern[str]  # the route path, matched whole
    max_age_s: int  # N: `s-maxage`, and how long this process keeps the body

    @property
    def cache_control(self) -> Header:
        return (b"cache-control", b"public, max-age=0, s-maxage=%d" % self.max_age_s)


# Plan D3. Order matters only where two patterns could match one path: by-code before a result
# (`/v1/drops/by-code/result` is the by-code route, a 404).
SHARED_READS: Final = (
    SharedRead("`GET /drops`", re.compile(r"/v1/drops"), 5),
    SharedRead("`GET /drops/by-code/{code}`", re.compile(r"/v1/drops/by-code/[^/]+"), 5),
    SharedRead("`GET /drops/{dropId}/result`", re.compile(r"/v1/drops/[^/]+/result"), 30),
    SharedRead("`GET /drops/{dropId}`", re.compile(r"/v1/drops/[^/]+"), 5),
    SharedRead("`GET /winners`", re.compile(r"/v1/winners"), 10),
)
SHARED_VARY: Final[Header] = (b"vary", b"Authorization, Origin")
_PREFIXES: Final = ("/v1/drops", "/v1/winners")
_CACHE_CONTROL: Final = b"cache-control"
_OVERHEAD: Final = 256  # bytes counted per entry beyond its key, headers and body


def shared_read(route_path: str) -> SharedRead | None:
    """The shared read a route path is, or None. Every request asks (a perf path): a prefix test first."""
    if not route_path.startswith(_PREFIXES):
        return None
    for read in SHARED_READS:
        if read.pattern.fullmatch(route_path):
            return read
    return None


def has_authorization(scope: Scope) -> bool:
    """Any Authorization header, whatever its value: such a request is never shared (`optional_user`'s
    test)."""
    return any(k.lower() == b"authorization" for k, _ in scope.get("headers", ()))


def sets_cache_control(headers: list[Header]) -> bool:
    """The route answered with a `Cache-Control` of its own (plan D4: a body that must not be shared)."""
    return any(k.lower() == _CACHE_CONTROL for k, _ in headers)


@dataclass(frozen=True, slots=True)
class _Entry:
    headers: tuple[Header, ...]  # the route's own (content-type, content-length), never an outer middleware's
    body: bytes
    stored_at: float  # the first request's start
    expires_at: float
    size: int


Key = tuple[str, bytes]  # the route path and the raw query string


class SharedReadCache:
    """This process's cache of the shared reads' anonymous 200s (module docstring). `route_path` is the path
    the router matches (`api._route_path`: `root_path` taken off)."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_bytes: int,
        route_path: Callable[[Scope], str],
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive (0 turns the cache off: don't add the middleware)")
        self.app = app
        self.max_bytes = max_bytes
        self.entry_max = max_bytes // 8
        self._route_path = route_path
        self._now = now
        self._entries: OrderedDict[Key, _Entry] = OrderedDict()
        self._bytes = 0
        self._in_flight: dict[Key, asyncio.Future[_Entry | None]] = {}

    @property
    def bytes_held(self) -> int:
        return self._bytes

    def __len__(self) -> int:
        return len(self._entries)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        read = self._shared(scope)
        if read is None:
            await self.app(scope, receive, send)
            return
        key: Key = (self._route_path(scope), bytes(scope.get("query_string", b"")))
        entry = self._fresh(key)
        if entry is None:
            leader = self._in_flight.get(key)
            if leader is None:
                await self._lead(key, read.max_age_s, scope, receive, send)
                return
            entry = await asyncio.shield(leader)  # a waiter's own cancel never cancels the leader's future
            if entry is None:  # nothing storable came of it: this request reads for itself
                await self._fetch(key, read.max_age_s, scope, receive, send)
                return
        await self._replay(entry, send)

    def _shared(self, scope: Scope) -> SharedRead | None:
        if scope["type"] != "http" or scope.get("method") != "GET":
            return None
        read = shared_read(self._route_path(scope))
        if read is None or has_authorization(scope):
            return None
        return read

    def _fresh(self, key: Key) -> _Entry | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        if self._now() >= entry.expires_at:
            self._drop(key)
            return None
        self._entries.move_to_end(key)
        return entry

    async def _lead(self, key: Key, max_age_s: int, scope: Scope, receive: Receive, send: Send) -> None:
        done: asyncio.Future[_Entry | None] = asyncio.get_running_loop().create_future()
        self._in_flight[key] = done
        entry: _Entry | None = None
        try:
            entry = await self._fetch(key, max_age_s, scope, receive, send)
        finally:  # also when the route raises or this request is cancelled: the waiters go on
            if self._in_flight.get(key) is done:
                del self._in_flight[key]
            if not done.done():
                done.set_result(entry)

    async def _fetch(
        self, key: Key, max_age_s: int, scope: Scope, receive: Receive, send: Send
    ) -> _Entry | None:
        """Runs the route, passing its answer on, and stores it when it is a complete 200 without a
        `Cache-Control` of its own and small enough."""
        started = self._now()
        headers: list[Header] = []
        chunks: list[bytes] = []
        size = _OVERHEAD + len(key[0]) + len(key[1])
        keep = complete = False

        async def capture(message: Message) -> None:
            nonlocal headers, size, keep, complete
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", ()))  # copied first: CORS adds to this list on its way
                keep = message["status"] == 200 and not sets_cache_control(headers)
                size += sum(len(k) + len(v) for k, v in headers)
            elif message["type"] == "http.response.body" and keep:
                body = bytes(message.get("body", b""))
                size += len(body)
                if size > self.entry_max:
                    keep = False
                    chunks.clear()
                else:
                    chunks.append(body)
                    complete = not message.get("more_body", False)
            await send(message)

        await self.app(scope, receive, capture)
        if not (keep and complete):
            return None
        entry = _Entry(tuple(headers), b"".join(chunks), started, started + max_age_s, size)
        self._store(key, entry)
        return entry

    def _store(self, key: Key, entry: _Entry) -> None:
        self._drop(key)
        self._entries[key] = entry
        self._bytes += entry.size
        while self._bytes > self.max_bytes:
            oldest = next(iter(self._entries))
            self._drop(oldest)

    def _drop(self, key: Key) -> None:
        entry = self._entries.pop(key, None)
        if entry is not None:
            self._bytes -= entry.size

    async def _replay(self, entry: _Entry, send: Send) -> None:
        age = max(0, int(self._now() - entry.stored_at))
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [*entry.headers, (b"age", str(age).encode("ascii"))],
            }
        )
        await send({"type": "http.response.body", "body": entry.body})
