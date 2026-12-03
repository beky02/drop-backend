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
it as a 500, never kept. Only GET, and only a query made of the route's own parameters (a junk one isn't a
key). Fresh for N seconds from the first request's start; a replay carries `Age`, rounded up. Bounded: about
`max_bytes` of keys, headers and bodies (least recently used out first), and a body over an eighth of that
isn't kept. A body that still shows a mask, a photo URL or a phone number is never kept (`personal`: fail
closed should a route forget plan D4). No clock is read but the one passed in (monotonic seconds by default).

Single-flight (B31 reviews and the re-read): concurrent misses of one key wait for the first request, at most
`min(lead_bound_s, N)` from its start; a storable answer is kept, the read taken off the flights and its
waiters released before the answer goes on to the first request's own client. A read older than that bound no
longer holds anyone: the next request leads. Waiters whose wait ran out re-gather once (the first takes over,
the others wait on it); after that, or when a read ends with nothing to share, each reads for itself. A waiter
never replays an answer past its N, and a late read never replaces a newer entry. A key whose last 200
couldn't be kept goes straight to the route for N seconds, as without the cache; these marks have a budget of
their own (an eighth of `max_bytes`). The key's query is the one the route reads (`normal_query`).
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Final
from urllib.parse import parse_qsl, urlencode

from starlette.types import ASGIApp, Message, Receive, Scope, Send

Header = tuple[bytes, bytes]


@dataclass(frozen=True, slots=True)
class SharedRead:
    operation: str  # as the contract's `Cache-Control` rule names it
    pattern: re.Pattern[str]  # the route path, matched whole
    max_age_s: int  # N: `s-maxage`, and how long this process keeps the body
    params: frozenset[str] = frozenset()  # the query parameters the route reads: any other isn't cached here

    @property
    def cache_control(self) -> Header:
        return (b"cache-control", b"public, max-age=0, s-maxage=%d" % self.max_age_s)


# Plan D3. Order matters only where two patterns could match one path: by-code before a result
# (`/v1/drops/by-code/result` is the by-code route, a 404).
SHARED_READS: Final = (
    SharedRead("`GET /drops`", re.compile(r"/v1/drops"), 5, frozenset({"status", "cursor"})),
    SharedRead("`GET /drops/by-code/{code}`", re.compile(r"/v1/drops/by-code/[^/]+"), 5),
    SharedRead("`GET /drops/{dropId}/result`", re.compile(r"/v1/drops/[^/]+/result"), 30),
    SharedRead("`GET /drops/{dropId}`", re.compile(r"/v1/drops/[^/]+"), 5),
    SharedRead("`GET /winners`", re.compile(r"/v1/winners"), 10, frozenset({"cursor", "q"})),
)
# One alternation in the table's order: the first alternative that matches the whole path is the read
_TABLE: Final = re.compile("|".join(f"(?P<r{i}>{r.pattern.pattern})" for i, r in enumerate(SHARED_READS)))
SHARED_VARY: Final[Header] = (b"vary", b"Authorization, Origin")
_PREFIXES: Final = ("/v1/drops", "/v1/winners")
_CACHE_CONTROL: Final = b"cache-control"
# Approximate: about what Python spends per entry (key tuple, bytes, header tuples, the entry, the dict node)
_OVERHEAD: Final = 768
# A storable body that still shows personal data is never kept (fail closed if a route forgets plan D4's
# `no-store`): a non-null mask or photo URL as Starlette's compact JSON writes it.
_PERSONAL: Final = (b'Mask":"', b'PhotoUrl":"', b'msisdn":"', b'phone":"')
QUERY_MAX: Final = 512  # bytes of a normalised query: the routes' own parameters are far shorter (200 + 60)
DEFAULT_LEAD_BOUND_S: Final = 5.0  # a pool wait (2 s), a connect (2 s) and a second for the reads


def shared_read(route_path: str) -> SharedRead | None:
    """The shared read a route path is, or None. Every request asks (a perf path): a prefix test, then one
    regex."""
    if not route_path.startswith(_PREFIXES):
        return None
    match = _TABLE.fullmatch(route_path)
    return None if match is None or match.lastgroup is None else SHARED_READS[int(match.lastgroup[1:])]


def has_authorization(scope: Scope) -> bool:
    """Any Authorization header, whatever its value: such a request is never shared (`optional_user`'s
    test)."""
    return any(k.lower() == b"authorization" for k, _ in scope.get("headers", ()))


def sets_cache_control(headers: Iterable[Header]) -> bool:
    """The route answered with a `Cache-Control` of its own (plan D4: a body that must not be shared)."""
    return any(k.lower() == _CACHE_CONTROL for k, _ in headers)


def personal(body: bytes) -> bool:
    """The tripwire: the body shows a mask, a photo URL or a phone number (`_PERSONAL`)."""
    return any(marker in body for marker in _PERSONAL)


@dataclass(frozen=True, slots=True)
class _Entry:
    headers: tuple[Header, ...]  # the route's own (content-type, content-length), never an outer middleware's
    body: bytes
    stored_at: float  # the first request's start
    expires_at: float
    size: int


@dataclass(frozen=True, slots=True)
class _Flight:
    done: asyncio.Future[_Entry | None]
    started: float


Key = tuple[str, bytes]  # the route path and the normalised query (`normal_query`)
Wait = Callable[[Awaitable[_Entry | None], float], Awaitable[_Entry | None]]


def normal_query(query: bytes, params: frozenset[str]) -> bytes | None:
    """The query as the route reads it, or None when it isn't a key here: the names and values decoded as
    Starlette decodes them, the last value of each name (what FastAPI takes), sorted. `?q=a`, `?%71=a`,
    `?q=x&q=a` and `?&&q=a` are one key. A name the route doesn't read, or a result over `QUERY_MAX` bytes,
    isn't a key (security review NIT 3, the re-read's NIT)."""
    if not query:
        return b""
    pairs = dict(parse_qsl(query.decode("latin-1"), keep_blank_values=True))
    if not pairs.keys() <= params:
        return None
    normal = urlencode(sorted(pairs.items())).encode("ascii")
    return normal if len(normal) <= QUERY_MAX else None


class SharedReadCache:
    """This process's cache of the shared reads' anonymous 200s (module docstring). `route_path` is the path
    the router matches (`api._route_path`: `root_path` taken off). `lead_bound_s`: the longest a request
    waits for another's read of its key (`wait`, `asyncio.wait_for` by default), never more than the read's N,
    and the age past which a read still running no longer holds new requests."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_bytes: int,
        route_path: Callable[[Scope], str],
        now: Callable[[], float] = time.monotonic,
        lead_bound_s: float = DEFAULT_LEAD_BOUND_S,
        wait: Wait = asyncio.wait_for,
    ) -> None:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive (0 turns the cache off: don't add the middleware)")
        self.app = app
        self.max_bytes = max_bytes
        self.entry_max = max_bytes // 8
        self.marks_max = max_bytes // 8  # the unshared marks' own budget, beside the entries'
        self.lead_bound_s = lead_bound_s
        self._route_path = route_path
        self._now = now
        self._wait = wait
        self._entries: OrderedDict[Key, _Entry] = OrderedDict()
        self._bytes = 0
        self._in_flight: dict[Key, _Flight] = {}
        self._unshared: OrderedDict[Key, float] = OrderedDict()  # key → until (monotonic s)
        self._marks_bytes = 0

    @property
    def bytes_held(self) -> int:
        return self._bytes

    @property
    def marks_bytes(self) -> int:
        return self._marks_bytes

    @property
    def in_flight(self) -> int:
        return len(self._in_flight)

    def __len__(self) -> int:
        return len(self._entries)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        found = self._shared(scope)
        if found is None:
            await self.app(scope, receive, send)
            return
        key, read = found
        entry = self._fresh(key)
        if entry is not None:
            await self._replay(entry, send)
        elif self._is_unshared(key):  # its answers aren't shared lately: no one waits on anyone
            await self.app(scope, receive, send)
        else:
            await self._join(key, read.max_age_s, scope, receive, send)

    async def _join(self, key: Key, max_age_s: int, scope: Scope, receive: Receive, send: Send) -> None:
        """Waits for the read of this key already running, or leads one. A wait lasts at most `bound` from
        that read's start (never more than N, so no replay is older than N: the re-read's MINOR 3). A read
        older than `bound` no longer holds anyone: the next request leads. Waiters whose wait ran out
        re-gather once: the first takes over and leads, the others wait on it, so a stuck read costs one read
        more, not one per waiter (the re-read's MINOR 1). After that, or when a read ends with nothing to
        share, each reads for itself."""
        bound = min(self.lead_bound_s, max_age_s)
        flight = self._in_flight.get(key)
        if flight is None or self._now() - flight.started >= bound:
            await self._lead(key, max_age_s, scope, receive, send)
            return
        for second in (False, True):
            finished, entry = await self._wait_for(flight, flight.started + bound - self._now())
            entry = self._usable(entry) or self._fresh(key)
            if entry is not None:
                await self._replay(entry, send)
                return
            if finished or second:
                break
            current = self._in_flight.get(key)
            if current is None or current is flight:  # the first whose wait ran out: it takes over
                await self._lead(key, max_age_s, scope, receive, send)
                return
            flight = current  # another took over: wait on that one, once
        await self._fetch(key, max_age_s, scope, receive, send)

    def _shared(self, scope: Scope) -> tuple[Key, SharedRead] | None:
        if scope["type"] != "http" or scope.get("method") != "GET":
            return None
        route = self._route_path(scope)
        read = shared_read(route)
        if read is None or has_authorization(scope):
            return None
        query = normal_query(bytes(scope.get("query_string", b"")), read.params)
        return None if query is None else ((route, query), read)

    def _usable(self, entry: _Entry | None) -> _Entry | None:
        """An entry a waiter was handed, if it is still within its N."""
        return entry if entry is not None and self._now() < entry.expires_at else None

    def _fresh(self, key: Key) -> _Entry | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        if self._now() >= entry.expires_at:
            self._drop(key)
            return None
        self._entries.move_to_end(key)
        return entry

    def _is_unshared(self, key: Key) -> bool:
        until = self._unshared.get(key)
        if until is None:
            return False
        if self._now() >= until:
            self._unmark(key)
            return False
        return True

    def _mark_unshared(self, key: Key, max_age_s: int) -> None:
        """A 200 that couldn't be kept (its own `Cache-Control`, too large, personal): for N seconds this
        key's requests go straight to the route, as without the cache, instead of each waiting for another's
        read first (concurrency review MINOR 1). Errors don't mark: a 409 before a drop ends turns into the
        200s of the close's burst. The marks have a budget of their own (`marks_max`), oldest out first."""
        self._unmark(key)
        self._unshared[key] = self._now() + max_age_s
        self._marks_bytes += _mark_size(key)
        while self._marks_bytes > self.marks_max:
            self._unmark(next(iter(self._unshared)))

    def _unmark(self, key: Key) -> None:
        if self._unshared.pop(key, None) is not None:
            self._marks_bytes -= _mark_size(key)

    async def _wait_for(self, flight: _Flight, within_s: float) -> tuple[bool, _Entry | None]:
        """(whether the read ended, what it kept). Shielded: a waiter's own cancel or timeout never cancels
        the leader's future."""
        try:
            return True, await self._wait(asyncio.shield(flight.done), max(within_s, 0.0))
        except TimeoutError:
            return False, None

    async def _lead(self, key: Key, max_age_s: int, scope: Scope, receive: Receive, send: Send) -> None:
        flight = _Flight(asyncio.get_running_loop().create_future(), self._now())
        self._in_flight[key] = flight  # a stuck one it replaces finishes on its own; its waiters moved on
        try:
            await self._fetch(key, max_age_s, scope, receive, send, flight=flight)
        finally:  # also when the route raises or this request is cancelled: the waiters go on
            self._land(key, flight, None)

    def _land(self, key: Key, flight: _Flight, entry: _Entry | None) -> None:
        """The read is over for its waiters: off the flights at once (a later request reads the entry, or
        leads), and its waiters released."""
        if self._in_flight.get(key) is flight:
            del self._in_flight[key]
        if not flight.done.done():
            flight.done.set_result(entry)

    async def _fetch(
        self,
        key: Key,
        max_age_s: int,
        scope: Scope,
        receive: Receive,
        send: Send,
        *,
        flight: _Flight | None = None,
    ) -> None:
        """Runs the route. A 200 without a `Cache-Control` of its own is held back until it is whole, stored
        if it is small enough and shows nothing personal, and the waiters released (`flight`) before it goes
        on to this request's own client: they never wait on that client's connection (security review MINOR 1,
        concurrency MINOR 2). Anything else passes straight on."""
        started = self._now()
        held: list[Message] = []
        chunks: list[bytes] = []
        size = _OVERHEAD + len(key[0]) + len(key[1])
        holding = False

        async def flush() -> None:
            nonlocal holding
            holding = False
            for message in held:
                await send(message)
            held.clear()

        async def capture(message: Message) -> None:
            nonlocal size, holding
            if message["type"] == "http.response.start" and message["status"] == 200:
                headers = list(message.get("headers", ()))  # copied first: CORS adds to this list on its way
                if sets_cache_control(headers):  # its own Cache-Control (plan D4): not shared, passed on
                    self._mark_unshared(key, max_age_s)
                else:
                    holding = True
                    held.append({**message, "headers": headers})
                    size += sum(len(k) + len(v) for k, v in headers)
                    return
            elif message["type"] == "http.response.body" and holding:
                body = bytes(message.get("body", b""))
                held.append(message)
                chunks.append(body)
                size += len(body)
                if size > self.entry_max:
                    self._mark_unshared(key, max_age_s)
                    await flush()
                    return
                if message.get("more_body", False):
                    return
                whole = b"".join(chunks)
                if personal(whole):
                    self._mark_unshared(key, max_age_s)
                else:
                    entry = _Entry(tuple(held[0]["headers"]), whole, started, started + max_age_s, size)
                    self._store(key, entry)
                    if flight is not None:
                        self._land(key, flight, entry)
                await flush()
                return
            await send(message)

        await self.app(scope, receive, capture)
        if holding:  # the route stopped before its body was whole: what it sent goes on, nothing is kept
            await flush()

    def _store(self, key: Key, entry: _Entry) -> None:
        """Keeps `entry` unless it is already past its N (a read that ran long) or the entry held is as new or
        newer (a stuck read finishing after the one that took over: the re-read's MINOR 2)."""
        held = self._entries.get(key)
        if self._now() >= entry.expires_at or (held is not None and held.stored_at >= entry.stored_at):
            return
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
        age = max(0, math.ceil(self._now() - entry.stored_at))  # up, so a cache after this can't pass N
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [*entry.headers, (b"age", str(age).encode("ascii"))],
            }
        )
        await send({"type": "http.response.body", "body": entry.body})


def _mark_size(key: Key) -> int:
    return _OVERHEAD // 4 + len(key[0]) + len(key[1])
