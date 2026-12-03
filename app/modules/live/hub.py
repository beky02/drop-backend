"""The live hub: one per gateway process (TDD §6; B08 plan §3.2–§3.5; ADR-014).

It owns which sockets follow which drops, the Redis channels those need (`drop:<id>` with the first local
socket of a drop, `user:<id>` with the first local socket of a signed-in user; both dropped with the last),
the per-drop coalescers and snapshot cache, and the feed's ups and downs. Everything runs on the event loop;
nothing here blocks or publishes.

**`sub` → snapshot → stream, with no gap** (§3.3). Each drop has an *epoch*, bumped by every message that
arrives for it. A subscription is attached in *syncing* state first (from then on its messages are buffered),
then gets a snapshot whose read began at or after its attach epoch (the cached one, one in flight, or a new
read: at most one read per drop per epoch). Then: the `snapshot`, the user's `you` if they are registered, and
the buffer minus what the snapshot covers. Why nothing is lost: the socket receives every message delivered
after it attached; anything committed before the read began is in the snapshot; anything committed after is
published after, so delivered after the attach. Redis losing a message is the one hole, closed by the feed
rules below.

**Fan-out** (§3.4). A message is stamped (`serverTime`), its masks checked, validated (dev and test),
serialized once per drop, and the same text goes to every socket's queue. `bid` goes through the drop's
`BidCoalescer`, `registered` through its `RegisteredCoalescer` (with a fresh count), lifecycle messages at
once after flushing a held bid. A `you` goes only to its user's sockets on that drop, never older than the
last one sent there.

**Feed loss** (§3.5). On `on_down` every subscription goes back to syncing (it buffers again) and a grace
timer starts. Back within `GATEWAY_FEED_GRACE_MS` → every subscription resyncs as if its socket had sent `sub`
again; otherwise every socket is closed with 1013. While the feed is down new sockets are refused with 1013.

**Players only** (B21a, ADR-019 §3: no watching without paying). Every socket has a session. After its
snapshot read a subscription is one of four `Mode`s: **ROOM** (the user is registered in the drop: everything
above, as before), **ENDED** (an ended drop the user wasn't in: its snapshot, then lifecycle messages only),
**LOBBY** (a LIVE or PAUSED drop the user isn't in: a `lobby` built from the same snapshot, then lifecycle
messages and `lobby.tick`), or **WAITING** (a SCHEDULED drop the user isn't in: nothing, then `started`,
`cancelled`, `postponed`; after `started` it resyncs into a LOBBY, what arrived meanwhile flushed after its
`lobby`). Each mode takes its own message types, checked when a message goes out and when a buffer is
flushed: an outsider never gets a `bid`, `registered` or `you`. Only a client's `sub` asks who the user is (a
member read after the snapshot read, `member_read_due` until a sync applies one); a resync after feed loss or
the start keeps an outsider's answer without reading it again, and a user who joins sends `sub` again for the
room (the contract).

**The lobby's ticks.** Any message on a drop's channel, or its clock reaching the next phase or 0:00 (one
timer per drop, on the gateway's estimate of the DB clock), marks the drop's lobby dirty while it has LOBBY
subscriptions. A dirty lobby is rebuilt at most once per `LOBBY_TICK_MS` from a snapshot whose read began
after it was marked (the shared cache and single-flight read above), and goes out as `lobby.tick` to each
lobby socket whose fields differ from what it holds (never from an older read than its own; never one read
before a lifecycle message: the next build decides). So the lobby costs at most one snapshot read per drop per
second per process, however many lobby sockets there are, and no Redis traffic.
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import functools
import json
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from app.modules.live.clock_sync import DbClock
from app.modules.live.coalesce import BidCoalescer, RegisteredCoalescer
from app.modules.live.connection import Conn
from app.modules.live.feed import Feed, FeedDownError
from app.modules.live.lobby import LobbyView, build_lobby
from app.modules.live.messages import (
    CLOSE_POLICY,
    CLOSE_REPLACED,
    CLOSE_TICKET,
    CLOSE_TRY_AGAIN,
    ERROR_NOT_FOUND,
    ERROR_TOO_MANY_SUBSCRIPTIONS,
    LIFECYCLE_TYPES,
    LOBBY,
    LOBBY_TICK,
    LOBBY_TYPES,
    ROOM_TYPES,
    WAITING_TYPES,
    dumps,
    error,
    guard_masks,
    pong,
    stamped,
    trim,
)
from app.modules.live.sessions import SessionCheckError, SessionChecks
from app.modules.live.snapshot import PublicSnapshot
from app.modules.live.source import LiveSource
from app.modules.live.validate import OutgoingValidator
from app.shared.config import Settings
from app.shared.errors import safe_error_fields
from app.shared.logging import get_logger

log = get_logger(__name__)

DROP_PREFIX: Final = "drop:"
USER_PREFIX: Final = "user:"
NOT_FOUND_BUDGET: Final = 5  # `error NOT_FOUND` answers per socket before it is closed (1008)
MISSING_TTL_MS: Final = 10_000  # a drop id a read found missing is answered from memory this long
MISSING_MAX: Final = 10_000
READY_SHARE: Final = 0.95  # /readyz says no above this share of GATEWAY_MAX_SOCKETS
LOBBY_TICK_MS: Final = 1000  # at most one `lobby.tick` per drop this often (the contract; a constant until
# `app/shared/config.py` can take a setting: B21a)


def drop_channel(drop_id: uuid.UUID) -> str:
    return f"{DROP_PREFIX}{drop_id}"


def user_channel(user_id: uuid.UUID) -> str:
    return f"{USER_PREFIX}{user_id}"


def _monotonic_ms() -> float:
    return time.monotonic() * 1000


def _retrieve(task: asyncio.Future[Any]) -> None:
    if not task.cancelled():
        task.exception()


class Handle(Protocol):
    def cancel(self) -> None: ...


CallLater = Callable[[float, Callable[[], None]], Handle]


def _call_later(delay_s: float, callback: Callable[[], None]) -> Handle:
    return asyncio.get_running_loop().call_later(delay_s, callback)


class Mode(enum.Enum):
    """What a subscription is, decided after its snapshot read (B21a)."""

    ROOM = "room"  # a player's
    LOBBY = "lobby"  # a LIVE or PAUSED drop the user isn't in: its clock and counts
    WAITING = "waiting"  # a SCHEDULED drop the user isn't in: its lifecycle messages until it starts
    ENDED = "ended"  # an ended drop the user wasn't in: its snapshot, then lifecycle messages only


OUTSIDER_MODES: Final = frozenset({Mode.LOBBY, Mode.WAITING, Mode.ENDED})  # not registered when last read


TAKES: Final[dict[Mode, frozenset[str]]] = {
    Mode.ROOM: ROOM_TYPES,
    Mode.LOBBY: LOBBY_TYPES,
    Mode.WAITING: WAITING_TYPES,
    Mode.ENDED: LIFECYCLE_TYPES,  # nothing follows an end; never a bid, `registered` or `you` by design
}


@dataclass(frozen=True, slots=True)
class Out:
    """A message ready to go: its type, seq and text, for `registered` the DB time of its count (for a
    `lobby.tick`, of its read), and for a `lobby.tick` its fields."""

    kind: str
    seq: int
    text: str
    counted_at_ms: int | None = None
    lobby: dict[str, Any] | None = None


@dataclass(eq=False)
class Subscription:
    conn: Conn
    drop_id: uuid.UUID
    syncing: bool = True
    generation: int = 0
    buffer: list[Out] = field(default_factory=list)
    mode: Mode | None = None  # None until its first sync decides
    takes: frozenset[str] = frozenset()  # the message types it is sent (TAKES[mode])
    lobby_seen: dict[str, Any] | None = None  # LOBBY: the fields of the last `lobby` / `lobby.tick` it got
    lobby_read_at: int = 0  # ... and the DB time of the read they came from (an older tick is never sent)
    member_read_due: bool = True  # a client `sub` asked who the user is; cleared once a sync applies a read


@dataclass(eq=False)
class DropState:
    drop_id: uuid.UUID
    bids: BidCoalescer
    registered: RegisteredCoalescer
    subs: dict[int, Subscription] = field(default_factory=dict)
    epoch: int = 0
    cache: PublicSnapshot | None = None
    cache_epoch: int = -1
    cache_read_at: float = 0.0  # monotonic ms when the cached snapshot's read began
    inflight: tuple[int, asyncio.Future[PublicSnapshot | None]] | None = None
    bid_timer: Handle | None = None
    registered_timer: Handle | None = None
    registered_task: asyncio.Task[None] | None = None
    registered_latest: dict[str, Any] | None = None
    registered_again: bool = False
    lobby_subs: int = 0  # subscriptions in Mode.LOBBY
    lobby_built_at: float | None = None  # monotonic ms when the last lobby build began
    lobby_timer: Handle | None = None  # the next build
    lobby_clock_timer: Handle | None = None  # the next phase or 0:00 (DB clock)
    lobby_task: asyncio.Task[None] | None = None
    lobby_again: bool = False  # marked dirty while a build was reading
    lifecycle_epoch: int = -1  # the epoch of the last lifecycle message (a build read before it is dropped)


class Channels:
    """Reference-counted channel subscriptions on the feed: subscribed with the first holder (confirmed before
    `acquire` returns), unsubscribed with the last."""

    def __init__(self, feed: Feed, spawn: Callable[[Coroutine[Any, Any, None]], None]) -> None:
        self._feed = feed
        self._spawn = spawn
        self._refs: dict[str, int] = {}
        self._ready: dict[str, asyncio.Future[None]] = {}

    def refs(self, name: str) -> int:
        return self._refs.get(name, 0)

    async def acquire(self, name: str) -> None:
        self._refs[name] = self._refs.get(name, 0) + 1
        ready = self._ready.get(name)
        if ready is None or (ready.done() and (ready.cancelled() or ready.exception() is not None)):
            ready = asyncio.ensure_future(self._feed.subscribe(name))
            ready.add_done_callback(_retrieve)
            self._ready[name] = ready
        try:
            await asyncio.shield(ready)
        except BaseException:
            self.release(name)
            raise

    def release(self, name: str) -> None:
        left = self._refs.get(name, 0) - 1
        if left > 0:
            self._refs[name] = left
            return
        self._refs.pop(name, None)
        self._ready.pop(name, None)
        self._spawn(self._feed.unsubscribe(name))


class Hub:
    def __init__(
        self,
        feed: Feed,
        source: LiveSource,
        settings: Settings,
        *,
        clock: DbClock | None = None,
        validator: OutgoingValidator | None = None,
        monotonic_ms: Callable[[], float] = _monotonic_ms,
        call_later: CallLater = _call_later,
        lobby_tick_ms: float = LOBBY_TICK_MS,
    ) -> None:
        self._feed = feed
        self._source = source
        self._settings = settings
        self.clock = clock or DbClock()
        self.validator = validator
        self._mono = monotonic_ms
        self._call_later = call_later  # the coalescing and lobby timers (tests drive a fake clock)
        self._lobby_tick_ms = lobby_tick_ms
        self._conns: dict[int, Conn] = {}
        self._by_user: dict[uuid.UUID, list[Conn]] = {}
        self._drops: dict[uuid.UUID, DropState] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._channels = Channels(feed, self._spawn)
        self._sessions = SessionChecks(source.live_sessions, self._spawn)  # connects: one read per batch
        self._grace: asyncio.TimerHandle | None = None
        self._admitting = 0  # sockets between the cap check and admission
        self._up = asyncio.Event()  # set by `on_up`, cleared by `on_down` (startup waits on it: B30)
        self._missing: OrderedDict[uuid.UUID, float] = OrderedDict()  # drop id → when a read found none

    # ------------------------------------------------------------------ introspection (readiness, tests)
    @property
    def ready(self) -> bool:
        return self._feed.up

    async def wait_ready(self, timeout_s: float) -> bool:
        """Startup (B30): wait at most `timeout_s` for the feed to be up; whether it is."""
        if not self._feed.up:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._up.wait(), timeout=timeout_s)
        return self._feed.up

    @property
    def accepting(self) -> bool:
        """For `/readyz`: the feed is up and this process is below `READY_SHARE` of `GATEWAY_MAX_SOCKETS`, so
        the load balancer sends new sockets elsewhere before they would be refused (security review)."""
        return self._feed.up and len(self._conns) < READY_SHARE * self._settings.gateway_max_sockets

    @property
    def sockets(self) -> int:
        return len(self._conns)

    def drop_watchers(self, drop_id: uuid.UUID) -> int:
        state = self._drops.get(drop_id)
        return 0 if state is None else len(state.subs)

    def modes(self, drop_id: uuid.UUID) -> dict[int, Mode | None]:
        """Each subscription's mode by socket id (tests)."""
        state = self._drops.get(drop_id)
        return {} if state is None else {cid: sub.mode for cid, sub in state.subs.items()}

    def server_time(self) -> str:
        return self.clock.server_time()

    # ------------------------------------------------------------------ tasks
    def _spawn(self, coro: Coroutine[Any, Any, Any]) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        task.add_done_callback(_retrieve)

    async def aclose(self) -> None:
        """Stop timers and background tasks (shutdown). Sockets are closed by the server (1012)."""
        self._sessions.close()  # no admit waits on a read that will never come
        if self._grace is not None:
            self._grace.cancel()
        for state in self._drops.values():
            self._cancel_timers(state)
        for task in list(self._tasks):
            task.cancel()
        for task in list(self._tasks):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    # ------------------------------------------------------------------ sockets
    async def admit(self, conn: Conn) -> int | None:
        """None = admitted; else the close code to refuse it with. The slot is counted before the session read
        and the user's channel, so a connect storm can't pass `GATEWAY_MAX_SOCKETS` (concurrency review). The
        session read is batched with the other connects' (B21g, `sessions.py`)."""
        if not self._feed.up or len(self._conns) + self._admitting >= self._settings.gateway_max_sockets:
            return CLOSE_TRY_AGAIN
        self._admitting += 1
        try:
            refused = await self._check_user(conn)
        finally:
            self._admitting -= 1
        if refused is not None:
            return refused
        self._conns[conn.id] = conn
        return None

    async def _check_user(self, conn: Conn) -> int | None:
        try:
            live = await self._sessions.live(conn.session_id, conn.user_id)
        except SessionCheckError:  # the batch's read failed (logged once for the batch), or shutdown
            return CLOSE_TRY_AGAIN
        if not live:
            return CLOSE_TICKET
        if not self._feed.up:  # lost during the read: a user channel still held would let it in
            return CLOSE_TRY_AGAIN
        try:
            await self._channels.acquire(user_channel(conn.user_id))
        except FeedDownError:
            return CLOSE_TRY_AGAIN
        conn.user_channel_held = True
        mine = self._by_user.setdefault(conn.user_id, [])
        mine.append(conn)
        while len(mine) > self._settings.gateway_max_sockets_per_user:
            mine.pop(0).close(CLOSE_REPLACED)
        return None

    def release(self, conn: Conn) -> None:
        """The socket is gone: drop its subscriptions and, with its user's last socket, the user's channel."""
        self._conns.pop(conn.id, None)
        for drop_id in list(conn.subs):
            self._detach(conn, drop_id)
        if conn.user_channel_held:
            conn.user_channel_held = False
            mine = self._by_user.get(conn.user_id)
            if mine is not None:
                if conn in mine:
                    mine.remove(conn)
                if not mine:
                    del self._by_user[conn.user_id]
            self._channels.release(user_channel(conn.user_id))

    def pong(self, conn: Conn, t0: float) -> None:
        self._send(conn, pong(t0, self.server_time()))

    def _send(self, conn: Conn, message: dict[str, Any]) -> None:
        shaped = trim(guard_masks(message))
        if shaped is None or (self.validator is not None and not self.validator.check(shaped)):
            return
        conn.send(dumps(shaped))

    # ------------------------------------------------------------------ sub / unsub
    async def sub(self, conn: Conn, drop_id: uuid.UUID) -> None:
        """A client's `sub`: attach (or reuse) the subscription and sync it, deciding its mode again (after a
        join, the room)."""
        if conn.closing:
            return
        sub = conn.subs.get(drop_id)
        if sub is not None:  # read who the user is again (after a join, the room), whichever sync runs next
            sub.member_read_due = True
        if sub is None:
            if drop_id in conn.pending:  # its first `sub` is on its way and will answer
                return
            if len(conn.subs) + len(conn.pending) >= self._settings.gateway_max_subscriptions:
                self._send(conn, error(ERROR_TOO_MANY_SUBSCRIPTIONS, drop_id, self.server_time()))
                return
            if self._recently_missing(drop_id):  # no SUBSCRIBE, no read: answered from memory
                self._not_found(conn, drop_id)
                return
        if not self._feed.up:
            if sub is None:  # an existing subscription resyncs when the feed is back
                conn.close(CLOSE_TRY_AGAIN)
            return
        if sub is None:
            conn.pending.add(drop_id)  # the slot is taken before any await: a burst can't pass the cap
            try:
                sub = await self._attach(conn, drop_id)
            finally:
                conn.pending.discard(drop_id)
            if sub is None:
                return
        await self._sync(sub)

    async def _attach(self, conn: Conn, drop_id: uuid.UUID) -> Subscription | None:
        """Subscribe the drop's channel (confirmed) and attach a new subscription, or None if the socket
        closed meanwhile or the feed failed (then it is closed with 1013)."""
        state = self._drops.get(drop_id)
        if state is None:
            state = DropState(
                drop_id,
                BidCoalescer(self._settings.gateway_bid_interval_ms),
                RegisteredCoalescer(self._settings.gateway_registered_interval_ms),
            )
            self._drops[drop_id] = state  # before the await: messages can follow the confirmation at once
        try:
            await self._channels.acquire(drop_channel(drop_id))
        except FeedDownError:
            self._forget_if_unwatched(drop_id)
            conn.close(CLOSE_TRY_AGAIN)
            return None
        except BaseException:
            self._forget_if_unwatched(drop_id)
            raise
        if not conn.is_open() or drop_id in conn.subs:  # closed, or attached by another path, meanwhile
            self._channels.release(drop_channel(drop_id))
            self._forget_if_unwatched(drop_id)
            return conn.subs.get(drop_id) if conn.is_open() else None
        state = self._drops[drop_id]
        sub = Subscription(conn, drop_id)
        conn.subs[drop_id] = sub
        state.subs[conn.id] = sub
        return sub

    def _recently_missing(self, drop_id: uuid.UUID) -> bool:
        seen = self._missing.get(drop_id)
        if seen is None:
            return False
        if self._mono() - seen > MISSING_TTL_MS:
            del self._missing[drop_id]
            return False
        return True

    def _not_found(self, conn: Conn, drop_id: uuid.UUID) -> None:
        """`error NOT_FOUND`, and a closed socket (1008) after `NOT_FOUND_BUDGET` of them: a real client only
        follows drops it found through the API, so a stream of unknown ids is a probe, and each costs a
        SUBSCRIBE and a read (B08 security review)."""
        conn.not_found += 1
        if conn.not_found > NOT_FOUND_BUDGET:
            conn.close(CLOSE_POLICY)
            return
        self._send(conn, error(ERROR_NOT_FOUND, drop_id, self.server_time()))

    def unsub(self, conn: Conn, drop_id: uuid.UUID) -> None:
        self._detach(conn, drop_id)

    def _detach(self, conn: Conn, drop_id: uuid.UUID) -> None:
        sub = conn.subs.pop(drop_id, None)
        conn.last_you.pop(drop_id, None)
        if sub is None:
            return
        sub.generation += 1  # a sync in flight for it stops
        state = self._drops.get(drop_id)
        if state is not None:
            state.subs.pop(conn.id, None)
            self._set_mode(state, sub, None)
        self._channels.release(drop_channel(drop_id))
        self._forget_if_unwatched(drop_id)

    def _forget_if_unwatched(self, drop_id: uuid.UUID) -> None:
        if self._channels.refs(drop_channel(drop_id)) == 0:
            state = self._drops.pop(drop_id, None)
            if state is not None:
                self._cancel_timers(state)

    # ------------------------------------------------------------------ snapshots
    def _current(self, sub: Subscription, generation: int) -> bool:
        return sub.generation == generation and sub.conn.subs.get(sub.drop_id) is sub and sub.conn.is_open()

    async def _sync(self, sub: Subscription, *, keep_buffer: bool = False) -> None:
        """The snapshot read, the mode, its first answer (snapshot and `you`, a `lobby`, or nothing), then the
        buffer minus what the snapshot covers and what the mode doesn't take; then live (§3.3, B21a). A
        resync (feed back, the drop started) keeps an outsider's answer without a member read, unless a
        client `sub` asked for one since (`member_read_due`). `keep_buffer`: what arrived since the caller
        started buffering is flushed too (the start transition)."""
        state = self._drops.get(sub.drop_id)
        if state is None:
            return
        sub.generation += 1
        generation = sub.generation
        sub.syncing = True
        if not keep_buffer:
            sub.buffer = []
        attach_epoch = state.epoch
        read_member = sub.member_read_due or sub.mode not in OUTSIDER_MODES
        try:
            snap = await self._snapshot(state, attach_epoch)
            you = None
            if snap is not None and read_member and self._current(sub, generation):
                you = await self._source.you(sub.drop_id, sub.conn.user_id, snap)
        except Exception as exc:  # the DB is down or slow: this socket reconnects later
            log.warning("live_snapshot_failed", **safe_error_fields(exc))
            if self._current(sub, generation):
                sub.conn.close(CLOSE_TRY_AGAIN)
            return
        if not self._current(sub, generation):
            return
        conn = sub.conn
        if snap is None:
            self._detach(conn, sub.drop_id)
            self._missing[sub.drop_id] = self._mono()
            while len(self._missing) > MISSING_MAX:
                self._missing.popitem(last=False)
            self._not_found(conn, sub.drop_id)
            return
        registered = you is not None and you.get("isRegistered") is True
        if read_member:
            sub.member_read_due = False  # applied: a later resync may keep this answer
        lobby = None if registered or snap.ended else build_lobby(snap, self.clock.now_ms())
        if registered:
            mode = Mode.ROOM
        elif snap.ended:
            mode = Mode.ENDED
        else:
            mode = Mode.WAITING if lobby is None else Mode.LOBBY
        self._set_mode(state, sub, mode)
        now = self.server_time()
        if mode in (Mode.ROOM, Mode.ENDED):
            self._send(conn, {**snap.payload, "serverTime": now, "isRegistered": registered})
            if registered and you is not None:
                self._send(conn, stamped(you, now))
                conn.last_you[sub.drop_id] = max(snap.seq, conn.last_you.get(sub.drop_id, -1))
        elif lobby is not None:
            self._send(conn, stamped(lobby.message(LOBBY), now))
            sub.lobby_seen, sub.lobby_read_at = lobby.fields, snap.read_at_ms
            if state.lobby_clock_timer is None:
                self._arm_lobby_clock(state, lobby.changes_at)
        buffered, sub.buffer = sub.buffer, []
        for i, out in enumerate(buffered):
            if out.kind not in sub.takes or self._covered(out, snap):
                continue
            if out.kind == LOBBY_TICK:  # newer than its lobby's read: sent only if it changes something
                if out.lobby is None or out.lobby == sub.lobby_seen:
                    continue
                sub.lobby_seen, sub.lobby_read_at = out.lobby, out.counted_at_ms or 0
                self._send(conn, stamped({"type": LOBBY_TICK, **out.lobby}, self.server_time()))  # now
                continue
            if out.kind == "you":
                if out.seq < conn.last_you.get(sub.drop_id, -1):  # older than one sent: as the live path
                    continue
                conn.last_you[sub.drop_id] = out.seq
            conn.send(out.text)
            if out.kind == "started" and mode is Mode.WAITING:  # its lobby next; what followed goes after it
                sub.buffer = buffered[i + 1 :]
                await self._sync(sub, keep_buffer=True)
                return
        sub.syncing = False
        if mode is Mode.LOBBY and state.epoch != attach_epoch:
            self._lobby_dirty(state)  # something arrived during the read: its lobby may be behind already

    def _set_mode(self, state: DropState, sub: Subscription, mode: Mode | None) -> None:
        if sub.mode is Mode.LOBBY and mode is not Mode.LOBBY:
            state.lobby_subs -= 1
            if state.lobby_subs == 0:  # nobody here watches its lobby: no more builds or clock ticks
                self._cancel_lobby(state)
        elif mode is Mode.LOBBY and sub.mode is not Mode.LOBBY:
            state.lobby_subs += 1
        sub.mode = mode
        sub.takes = frozenset() if mode is None else TAKES[mode]
        if mode is not Mode.LOBBY:
            sub.lobby_seen, sub.lobby_read_at = None, 0

    @staticmethod
    def _covered(out: Out, snap: PublicSnapshot) -> bool:
        """What a snapshot already shows, so the flush after it drops it (§3.3, step 7)."""
        if out.kind in ("bid", "you"):
            return out.seq <= snap.seq
        if out.kind in ("registered", LOBBY_TICK):  # counted (or built from a read) before the snapshot's
            return out.counted_at_ms is not None and out.counted_at_ms < snap.read_at_ms
        return out.seq < snap.seq  # lifecycle: a bid committed after it, so the snapshot shows its effect

    async def _snapshot(self, state: DropState, attach_epoch: int) -> PublicSnapshot | None:
        """A snapshot whose read began at or after `attach_epoch`: the cached one (if no message arrived since
        its read began, and it is younger than `GATEWAY_SNAPSHOT_CACHE_MS`: an opt-out sends no event, so the
        age bounds how long a hidden number can still show), one in flight, or a new read."""
        started = self._mono()
        max_age = self._settings.gateway_snapshot_cache_ms
        if (
            state.cache is not None
            and state.cache_epoch >= attach_epoch
            and started - state.cache_read_at <= max_age
        ):
            return state.cache
        if state.inflight is not None and state.inflight[0] >= attach_epoch:
            return await asyncio.shield(state.inflight[1])
        epoch = state.epoch
        read = asyncio.ensure_future(self._source.snapshot(state.drop_id))
        state.inflight = (epoch, read)

        def done(task: asyncio.Future[PublicSnapshot | None]) -> None:
            if state.inflight is not None and state.inflight[1] is task:
                state.inflight = None
            if task.cancelled() or task.exception() is not None:
                return
            result = task.result()
            if result is not None and epoch >= state.cache_epoch:
                state.cache, state.cache_epoch, state.cache_read_at = result, epoch, started

        read.add_done_callback(done)
        return await asyncio.shield(read)

    # ------------------------------------------------------------------ the feed
    def on_message(self, channel: str, data: bytes) -> None:
        try:
            if channel.startswith(DROP_PREFIX):
                self._on_drop_message(uuid.UUID(channel[len(DROP_PREFIX) :]), data)
            elif channel.startswith(USER_PREFIX):
                self._on_user_message(uuid.UUID(channel[len(USER_PREFIX) :]), data)
        except ValueError:
            log.error("live_bad_channel")

    @staticmethod
    def _payload(data: bytes, drop_id: uuid.UUID | None) -> dict[str, Any] | None:
        """A relayed outbox payload: a JSON object with a string `type`, an integer `seq` and (for drop
        channels) this channel's `dropId`. Anything else is dropped, logged by type only."""
        try:
            payload = json.loads(data)
        except ValueError:
            log.error("live_bad_payload", reason="json")
            return None
        if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
            log.error("live_bad_payload", reason="shape")
            return None
        seq = payload.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
            log.error("live_bad_payload", reason="seq", message_type=str(payload["type"])[:40])
            return None
        if drop_id is not None and payload.get("dropId") != str(drop_id):
            log.error("live_bad_payload", reason="drop", message_type=str(payload["type"])[:40])
            return None
        return payload

    def _on_drop_message(self, drop_id: uuid.UUID, data: bytes) -> None:
        state = self._drops.get(drop_id)
        if state is None:  # nobody here follows it any more (an UNSUBSCRIBE in flight)
            return
        state.epoch += 1
        payload = self._payload(data, drop_id)
        if payload is None:
            return
        kind = payload["type"]
        now = self._mono()
        if kind == "bid":
            out = state.bids.offer(payload, now)
            if out and state.bid_timer is not None:  # sent now: the timer was the old window's
                state.bid_timer.cancel()
                state.bid_timer = None
            for message in out:
                self._emit(state, message)
            self._arm_bid_timer(state)
        elif kind == "registered":
            now_out = state.registered.offer(payload, now)
            if now_out is not None:
                self._emit_registered(state, now_out)
            else:
                self._arm_registered_timer(state)
        elif kind in LIFECYCLE_TYPES:
            state.lifecycle_epoch = state.epoch
            self._flush_bids(state)
            self._emit(state, payload)
        else:
            log.warning("live_unknown_type", message_type=kind[:40])
            return
        self._lobby_dirty(state)

    def _on_user_message(self, user_id: uuid.UUID, data: bytes) -> None:
        payload = self._payload(data, None)
        if payload is None:
            return
        if payload["type"] != "you":
            log.warning("live_unknown_type", message_type=str(payload["type"])[:40])
            return
        try:
            drop_id = uuid.UUID(str(payload.get("dropId")))
        except ValueError:
            log.error("live_bad_payload", reason="drop", message_type="you")
            return
        state = self._drops.get(drop_id)
        if state is not None:  # a cached snapshot read before this `you` arrived can't serve a later attach
            state.epoch += 1
        conns = [c for c in self._by_user.get(user_id, ()) if drop_id in c.subs]
        if not conns:
            return
        out = self._out(payload)
        if out is None:
            return
        for conn in conns:
            sub = conn.subs[drop_id]
            if sub.syncing:
                self._buffer(sub, out)
            elif "you" in sub.takes and out.seq >= conn.last_you.get(drop_id, -1):
                conn.last_you[drop_id] = out.seq
                conn.send(out.text)

    def _out(self, payload: dict[str, Any], counted_at_ms: int | None = None) -> Out | None:
        message = trim(guard_masks(stamped(payload, self.server_time())))
        if message is None or (self.validator is not None and not self.validator.check(message)):
            return None
        return Out(str(message["type"]), int(message["seq"]), dumps(message), counted_at_ms)

    def _buffer(self, sub: Subscription, out: Out) -> None:
        if sub.conn.closing:
            return
        sub.buffer.append(out)
        if len(sub.buffer) > self._settings.gateway_send_queue_max:
            sub.conn.close(CLOSE_TRY_AGAIN)
            sub.buffer = []

    def _emit(self, state: DropState, payload: dict[str, Any], counted_at_ms: int | None = None) -> None:
        out = self._out(payload, counted_at_ms)
        if out is None:
            return
        kind = out.kind
        for sub in list(state.subs.values()):
            if sub.syncing:
                self._buffer(sub, out)
            elif kind in sub.takes:
                sub.conn.send(out.text)
                if kind == "started" and sub.mode is Mode.WAITING:  # its lobby, from a read after the start
                    sub.syncing, sub.buffer = True, []  # from now on buffered, flushed after the lobby
                    self._spawn(self._sync(sub, keep_buffer=True))

    # ------------------------------------------------------------------ coalescing timers
    def _cancel_timers(self, state: DropState) -> None:
        for handle in (state.bid_timer, state.registered_timer):
            if handle is not None:
                handle.cancel()
        state.bid_timer = state.registered_timer = None
        if state.registered_task is not None:
            state.registered_task.cancel()
        self._cancel_lobby(state)

    def _later(self, due_ms: float, callback: Callable[[DropState], None], state: DropState) -> Handle:
        delay = max(0.0, (due_ms - self._mono()) / 1000)
        return self._call_later(delay, functools.partial(callback, state))

    def _arm_bid_timer(self, state: DropState) -> None:
        due = state.bids.due_at
        if due is not None and state.bid_timer is None:
            state.bid_timer = self._later(due, self._bid_window_ended, state)

    def _bid_window_ended(self, state: DropState) -> None:
        state.bid_timer = None
        if self._drops.get(state.drop_id) is state:
            for message in state.bids.flush(self._mono()):
                self._emit(state, message)

    def _flush_bids(self, state: DropState) -> None:
        if state.bid_timer is not None:
            state.bid_timer.cancel()
            state.bid_timer = None
        for message in state.bids.flush(self._mono()):
            self._emit(state, message)

    def _arm_registered_timer(self, state: DropState) -> None:
        due = state.registered.due_at
        if due is not None and state.registered_timer is None:
            state.registered_timer = self._later(due, self._registered_window_ended, state)

    def _registered_window_ended(self, state: DropState) -> None:
        state.registered_timer = None
        if self._drops.get(state.drop_id) is state:
            message = state.registered.flush(self._mono())
            if message is not None:
                self._emit_registered(state, message)

    def _emit_registered(self, state: DropState, payload: dict[str, Any]) -> None:
        """Send `registered` with a count read now (D4); one read per drop at a time, in order."""
        state.registered_latest = payload
        if state.registered_task is not None and not state.registered_task.done():
            state.registered_again = True
            return
        task = asyncio.ensure_future(self._registered_loop(state))
        task.add_done_callback(_retrieve)
        state.registered_task = task

    async def _registered_loop(self, state: DropState) -> None:
        while True:
            payload = state.registered_latest
            state.registered_again = False
            if payload is None or not self._takes_registered(state):
                return
            count, counted_at = int(payload["registeredCount"]), None
            try:
                count, counted_at = await self._source.registered_count(state.drop_id)
            except Exception as exc:  # the latest count received goes out instead
                log.warning("live_recount_failed", **safe_error_fields(exc))
            if self._drops.get(state.drop_id) is not state:
                return
            message = {"type": "registered", "dropId": str(state.drop_id), "seq": payload["seq"]}
            self._emit(state, {**message, "registeredCount": count}, counted_at)
            if not state.registered_again:
                return

    @staticmethod
    def _takes_registered(state: DropState) -> bool:
        """Whether a subscription here can still get a `registered`: a ROOM one, or one syncing (it may turn
        out a ROOM, and its buffer is flushed then). Else no recount (B21g; B21a concurrency m5). Safe because
        the message bumped `state.epoch` when it arrived (`_on_drop_message`) and `_snapshot` serves a cached
        or in-flight read only from that epoch on: a sync that starts later reads after the message, so after
        its commit, and its snapshot holds the count. A change to that cache rule must keep this."""
        return any(sub.syncing or "registered" in sub.takes for sub in state.subs.values())

    # ------------------------------------------------------------------ the lobby's ticks (B21a)
    def _lobby_dirty(self, state: DropState) -> None:
        """The drop's lobby may have changed: rebuild it, at most once per `lobby_tick_ms`, from a snapshot
        read that begins after now."""
        if state.lobby_subs == 0:
            return
        if state.lobby_task is not None and not state.lobby_task.done():
            state.lobby_again = True  # the build in flight may have read before this: one more after it
            return
        self._arm_lobby_build(state)

    def _arm_lobby_build(self, state: DropState) -> None:
        if state.lobby_timer is not None:
            return
        built = state.lobby_built_at
        due = self._mono() if built is None else built + self._lobby_tick_ms
        state.lobby_timer = self._later(due, self._lobby_due, state)

    def _lobby_due(self, state: DropState) -> None:
        state.lobby_timer = None
        if self._drops.get(state.drop_id) is not state or state.lobby_subs == 0:
            return
        task = asyncio.ensure_future(self._lobby_build(state))
        self._tasks.add(task)  # `aclose` cancels and awaits it
        task.add_done_callback(self._tasks.discard)
        task.add_done_callback(_retrieve)
        state.lobby_task = task

    async def _lobby_build(self, state: DropState) -> None:
        """One build: a snapshot whose read began now (or later), its lobby at the gateway's DB-clock
        estimate, a `lobby.tick` if the fields differ from the last tick's, and the clock timer for the
        next phase or 0:00. A failed read is tried again after the interval (logged by type)."""
        state.lobby_again = False
        read_epoch = state.epoch
        snap: PublicSnapshot | None = None
        try:
            snap = await self._snapshot(state, read_epoch)
        except Exception as exc:
            log.warning("live_lobby_read_failed", **safe_error_fields(exc))
            state.lobby_again = True
        state.lobby_built_at = self._mono()  # the next one a full interval after this one goes out
        if self._drops.get(state.drop_id) is not state or state.lobby_subs == 0:
            return
        if state.lifecycle_epoch > read_epoch:
            snap = None  # a pause, resume, close or cancel arrived during the read: the next build decides
        if snap is not None:
            lobby = build_lobby(snap, self.clock.now_ms())
            self._arm_lobby_clock(state, None if lobby is None else lobby.changes_at)
            if lobby is not None:
                self._emit_lobby(state, lobby, snap.read_at_ms)
        if state.lobby_again:
            self._arm_lobby_build(state)

    def _emit_lobby(self, state: DropState, lobby: LobbyView, read_at_ms: int) -> None:
        """`lobby.tick` to each LOBBY subscription whose last lobby fields differ (serialized once;
        compared once per distinct fields object, since every socket that got the last tick holds the same
        one). "Only when changed" is per subscription: one that synced from a newer read than the last tick
        is never left behind a change, and never gets a tick equal to what it holds or built from an older
        read than what it holds (two reads can finish out of order). A syncing one buffers it (the flush
        decides)."""
        message = trim(guard_masks(stamped(lobby.message(LOBBY_TICK), self.server_time())))
        if message is None or (self.validator is not None and not self.validator.check(message)):
            return
        out = Out(LOBBY_TICK, int(message["seq"]), dumps(message), read_at_ms, lobby.fields)
        differs: dict[int, tuple[object, bool]] = {}  # by identity; the value keeps the object alive
        for sub in list(state.subs.values()):
            if sub.syncing:
                self._buffer(sub, out)
            elif sub.mode is Mode.LOBBY and sub.lobby_read_at <= read_at_ms:  # never older than it holds
                seen = sub.lobby_seen
                memo = differs.get(id(seen))
                if memo is None:
                    memo = differs[id(seen)] = (seen, seen != lobby.fields)
                changed = memo[1]
                if changed:
                    sub.lobby_seen, sub.lobby_read_at = lobby.fields, read_at_ms
                    sub.conn.send(out.text)

    def _arm_lobby_clock(self, state: DropState, changes_at: int | None) -> None:
        """One timer per drop at its lobby's next change on the clock alone (the next phase, or 0:00), on the
        gateway's estimate of the DB clock; +1 ms so the build it causes is at or after that moment."""
        if state.lobby_clock_timer is not None:
            state.lobby_clock_timer.cancel()
            state.lobby_clock_timer = None
        if changes_at is None or state.lobby_subs == 0:
            return
        due = self._mono() + max(0, changes_at - self.clock.now_ms()) + 1
        state.lobby_clock_timer = self._later(due, self._lobby_clock_due, state)

    def _lobby_clock_due(self, state: DropState) -> None:
        state.lobby_clock_timer = None
        if self._drops.get(state.drop_id) is state:
            self._lobby_dirty(state)

    def _cancel_lobby(self, state: DropState) -> None:
        for handle in (state.lobby_timer, state.lobby_clock_timer):
            if handle is not None:
                handle.cancel()
        state.lobby_timer = state.lobby_clock_timer = None
        if state.lobby_task is not None:
            state.lobby_task.cancel()
            state.lobby_task = None
        state.lobby_again = False

    # ------------------------------------------------------------------ feed down / up
    def on_down(self) -> None:
        """Messages may be lost from now on: everyone buffers again until a fresh snapshot (D12)."""
        self._up.clear()
        for state in self._drops.values():
            state.epoch += 1
            state.cache, state.inflight = None, None
            for sub in state.subs.values():
                sub.generation += 1  # a sync in flight would miss what the outage lost
                sub.syncing = True
                sub.buffer = []
        if self._grace is None:
            grace_s = self._settings.gateway_feed_grace_ms / 1000
            self._grace = asyncio.get_running_loop().call_later(grace_s, self._feed_lost)

    def on_up(self) -> None:
        self._up.set()
        if self._grace is not None:
            self._grace.cancel()
            self._grace = None
        resync = [
            sub for state in self._drops.values() for sub in state.subs.values() if not sub.conn.closing
        ]
        for state in self._drops.values():
            state.epoch += 1
            state.cache, state.inflight = None, None
        log.info("live_resync", subscriptions=len(resync))
        for sub in resync:
            self._spawn(self._sync(sub))

    def _feed_lost(self) -> None:
        self._grace = None
        if self._feed.up:
            return
        log.warning("live_feed_lost", sockets=len(self._conns))
        for conn in list(self._conns.values()):
            conn.close(CLOSE_TRY_AGAIN)

    # ------------------------------------------------------------------ sessions
    async def recheck_sessions(self) -> int:
        """Close every signed-in socket whose session ended or whose user is no longer ACTIVE (4401).
        Returns how many were closed. A failed read closes nobody."""
        signed_in = list(self._conns.values())  # every socket has a session (B21a)
        pairs = {(c.session_id, c.user_id) for c in signed_in}
        if not pairs:
            return 0
        try:
            live = await self._source.live_sessions(pairs)
        except Exception as exc:
            log.warning("live_session_check_failed", check="recheck", **safe_error_fields(exc))
            return 0
        closed = 0
        for conn in signed_in:
            if conn.session_id not in live:
                conn.close(CLOSE_TICKET)
                closed += 1
        if closed:
            log.info("live_sessions_ended", sockets=closed)
        return closed

    async def run_session_recheck(self, stop: asyncio.Event, every_s: float) -> None:
        while not stop.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=every_s)
            if not stop.is_set():
                await self.recheck_sessions()
