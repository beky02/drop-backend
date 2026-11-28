"""B21g: the connect-time session checks, batched (`app/modules/live/sessions.py` through `Hub.admit`).

A storm of admits costs one `live_sessions` read per batch, never one per socket; each socket is still decided
on its own pair, by a read that began after it arrived. Driven by `FakeSource`'s session gate and `settle()`:
no sleep, no clock (B13a).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Coroutine
from typing import Any

import pytest
from structlog.testing import capture_logs

from app.modules.live.hub import Hub, user_channel
from app.modules.live.messages import CLOSE_TICKET, CLOSE_TRY_AGAIN
from app.modules.live.sessions import BATCH_MAX, SessionCheckError, SessionChecks
from app.modules.live.tickets import TicketClaims
from tests.unit.live.fakes import Client, FakeFeed, FakeSource, new_user, settings, settle


class Rig:
    def __init__(self, **overrides: Any) -> None:
        self.feed = FakeFeed()
        self.source = FakeSource()
        self.hub = Hub(self.feed, self.source, settings(**overrides))
        self.feed.start(self.hub)
        self.clients: list[Client] = []

    def client(self, claims: TicketClaims | None = None) -> Client:
        c = Client(self.hub, claims or new_user())
        self.clients.append(c)
        return c

    def admitting(self, clients: list[Client]) -> list[asyncio.Task[int | None]]:
        return [asyncio.create_task(c.admit()) for c in clients]

    async def admit_all(self, clients: list[Client]) -> list[int | None]:
        return list(await asyncio.gather(*(c.admit() for c in clients)))

    def sizes(self) -> list[int]:
        return [len(pairs) for pairs in self.source.session_reads]


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    r = Rig()
    yield r
    r.source.release_sessions()
    for c in r.clients:
        c.leave()
    await r.hub.aclose()


# ------------------------------------------------------------------ criterion 1: one read per window
async def test_a_lone_admit_is_read_at_once(rig: Rig) -> None:
    c = rig.client()
    assert await c.admit() is None
    assert rig.sizes() == [1]
    assert rig.source.session_reads[0] == {(c.conn.session_id, c.conn.user_id)}
    assert rig.hub.sockets == 1


async def test_admits_together_share_one_read(rig: Rig) -> None:
    clients = [rig.client() for _ in range(50)]
    assert await rig.admit_all(clients) == [None] * 50
    assert rig.sizes() == [50]
    assert rig.hub.sockets == 50


async def test_admits_during_a_read_share_the_next_one(rig: Rig) -> None:
    rig.source.hold_sessions()
    first = rig.admitting([rig.client()])
    await settle()
    assert rig.sizes() == [1]  # in flight, held
    later = rig.admitting([rig.client() for _ in range(50)])
    await settle()
    assert rig.sizes() == [1]  # they wait for the next read, not one each
    rig.source.release_sessions()
    assert await asyncio.gather(*first, *later) == [None] * 51
    assert rig.sizes() == [1, 50]
    assert rig.hub.sockets == 51


async def test_a_batch_holds_at_most_batch_max_pairs(rig: Rig) -> None:
    rig.source.hold_sessions()
    first = rig.admitting([rig.client()])
    await settle()
    later = rig.admitting([rig.client() for _ in range(BATCH_MAX + 10)])
    await settle()
    rig.source.release_sessions()
    assert set(await asyncio.gather(*first, *later)) == {None}
    assert rig.sizes() == [1, BATCH_MAX, 10]


# ------------------------------------------------------------------ criterion 2: the check holds
async def test_a_revoked_or_ended_session_is_refused_in_a_batch(rig: Rig) -> None:
    clients = [rig.client() for _ in range(6)]
    dead = {clients[1].conn.session_id, clients[4].conn.session_id}
    rig.source.live = {c.conn.session_id for c in clients} - dead
    refused = await rig.admit_all(clients)
    assert refused == [None, CLOSE_TICKET, None, None, CLOSE_TICKET, None]
    assert rig.sizes() == [6]
    assert rig.hub.sockets == 4
    assert user_channel(clients[1].conn.user_id) not in rig.feed.subscribed


async def test_a_read_in_flight_never_answers_a_later_socket(rig: Rig) -> None:
    """Two sockets of one session: the second arrives while the first one's read is in flight, then the
    session is revoked. The second is decided by a read of its own, after the revoke: refused."""
    claims = new_user()
    rig.source.hold_sessions()
    first = rig.admitting([rig.client(claims)])
    await settle()
    rig.source.live = set()  # revoked after the first read began
    second = rig.admitting([rig.client(claims)])
    await settle()
    rig.source.release_sessions()
    assert await asyncio.gather(*first, *second) == [None, CLOSE_TICKET]  # the first: the recheck's to close
    assert rig.sizes() == [1, 1]


async def test_one_session_id_with_two_users_is_read_apart(rig: Rig) -> None:
    """`live_sessions` answers with session ids: `(S, B)` read with `(S, A)` would pass on A's session."""
    owner, intruder = new_user(), new_user()
    forged = TicketClaims(intruder.user_id, owner.session_id)
    rig.source.session_users[owner.session_id] = owner.user_id
    clients = [rig.client(owner), rig.client(forged), rig.client()]
    assert await rig.admit_all(clients) == [None, CLOSE_TICKET, None]
    assert rig.sizes() == [2, 1]
    assert rig.source.session_reads[1] == {(owner.session_id, intruder.user_id)}


async def test_two_sockets_of_one_session_share_a_read(rig: Rig) -> None:
    claims = new_user()
    assert await rig.admit_all([rig.client(claims), rig.client(claims)]) == [None, None]
    assert rig.sizes() == [1]  # one pair, asked once
    assert rig.hub.sockets == 2


# ------------------------------------------------------------------ criterion 3: failure and caps
async def test_a_failed_read_refuses_each_waiting_socket_1013() -> None:
    r = Rig(gateway_max_sockets=20)
    r.source.fail_sessions = True
    with capture_logs() as logs:
        refused = await r.admit_all([r.client() for _ in range(20)])
    assert refused == [CLOSE_TRY_AGAIN] * 20
    failed = [e for e in logs if e["event"] == "live_session_check_failed"]
    assert len(failed) == 1 and failed[0]["sockets"] == 20 and failed[0]["log_level"] == "warning"
    fields = {
        "event",
        "log_level",
        "check",
        "sockets",
        "exc_type",
        "cause",
        "sqlstate",
        "constraint",
        "frames",
    }
    assert set(failed[0]) <= fields and "db down" not in str(failed[0])  # no message: `safe_error_fields`
    assert failed[0]["check"] == "connect"  # the recheck's says "recheck" (security review NIT 2)
    assert r.sizes() == [20]
    r.source.fail_sessions = False  # the next admits read again, and every slot is free
    assert await r.admit_all([r.client() for _ in range(20)]) == [None] * 20
    assert r.sizes() == [20, 20] and r.hub.sockets == 20
    for c in r.clients:
        c.leave()
    await r.hub.aclose()


async def test_waiting_admits_count_toward_the_socket_cap() -> None:
    r = Rig(gateway_max_sockets=5)
    r.source.hold_sessions()
    waiting = r.admitting([r.client() for _ in range(5)])
    await settle()
    assert await r.client().admit() == CLOSE_TRY_AGAIN  # the 6th: refused before any read
    assert r.sizes() == [5]
    r.source.release_sessions()
    assert await asyncio.gather(*waiting) == [None] * 5
    assert r.hub.sockets == 5
    for c in r.clients:
        c.leave()
    await r.hub.aclose()


async def test_a_cancelled_admit_leaves_the_others_admitted() -> None:
    r = Rig(gateway_max_sockets=4)
    r.source.hold_sessions()
    held = r.admitting([r.client() for _ in range(2)])  # read 1, held
    await settle()
    queued = r.admitting([r.client() for _ in range(2)])  # wait for read 2
    await settle()
    held[0].cancel()  # its socket's task goes away mid-read
    queued[0].cancel()  # ... and one before its read began
    await settle()
    r.source.release_sessions()
    results = await asyncio.gather(*held, *queued, return_exceptions=True)
    assert isinstance(results[0], asyncio.CancelledError) and isinstance(results[2], asyncio.CancelledError)
    assert results[1] is None and results[3] is None
    assert r.sizes() == [2, 1]  # the cancelled one never reached read 2
    assert r.hub.sockets == 2
    assert await r.admit_all([r.client(), r.client()]) == [None, None]  # their slots were given back
    assert r.hub.sockets == 4
    for c in r.clients:
        c.leave()
    await r.hub.aclose()


async def test_aclose_leaves_no_admit_waiting() -> None:
    r = Rig()
    r.source.hold_sessions()
    held = r.admitting([r.client() for _ in range(3)])
    await settle()
    queued = r.admitting([r.client() for _ in range(3)])
    await settle()
    await r.hub.aclose()  # cancels the read in flight; refuses the queue
    await settle()
    assert all(t.done() for t in (*held, *queued))
    assert [t.result() for t in (*held, *queued)] == [CLOSE_TRY_AGAIN] * 6
    assert await r.client().admit() == CLOSE_TRY_AGAIN  # and any later one, at once
    assert r.sizes() == [3]


async def test_the_recheck_reads_on_its_own_during_a_connect_read(rig: Rig) -> None:
    """A storm of connects never holds up the recheck: one connect read at a time holds one of the
    `SESSION_READS` permits (`FakeSource` has them too), so the recheck's read starts on the other."""
    admitted = rig.client()
    assert await admitted.admit() is None
    rig.source.hold_sessions()
    waiting = rig.admitting([rig.client() for _ in range(3)])
    await settle()
    recheck = asyncio.create_task(rig.hub.recheck_sessions())
    await settle()
    assert rig.sizes() == [1, 3, 1]  # the recheck's read started at once, beside the held connect read
    rig.source.release_sessions()
    assert await recheck == 0
    assert await asyncio.gather(*waiting) == [None] * 3


async def test_aclose_before_a_scheduled_read_starts_leaves_no_admit_waiting() -> None:
    """Review M1 (both reviewers): `aclose` runs after the batch was taken for a read but before that read's
    task took its first step. Cancelling a task that never started runs none of its body, so `close()`
    refuses that batch itself."""
    r = Rig()
    admit = asyncio.create_task(r.client().admit())
    await asyncio.sleep(0)  # the admit joins and schedules the read's start
    await asyncio.create_task(r.hub.aclose())  # its first step runs after that start: the read is spawned,
    await settle()  # then cancelled before its own first step
    assert r.source.session_reads == []  # it never ran
    assert admit.done() and admit.result() == CLOSE_TRY_AGAIN


async def test_the_feed_lost_during_the_read_refuses_the_socket() -> None:
    """Review NIT 4: a user's channel still held by their other socket would admit a new one with the feed
    down (after the grace sweep had closed the others): the feed is checked again after the read."""
    r = Rig()
    claims = new_user()
    first = r.client(claims)
    assert await first.admit() is None
    r.source.hold_sessions()
    second = r.admitting([r.client(claims)])
    await settle()
    r.feed.up = False  # lost while the read was in flight (the hub's own handling is not the point here)
    r.source.release_sessions()
    assert await asyncio.gather(*second) == [CLOSE_TRY_AGAIN]
    r.feed.up = True
    for c in r.clients:
        c.leave()
    await r.hub.aclose()


class _Spawn:
    """`SessionChecks`' spawn, as the hub's: tasks kept until done, cancelled at the end."""

    def __init__(self) -> None:
        self.tasks: set[asyncio.Task[None]] = set()

    def __call__(self, coro: Coroutine[object, object, None]) -> None:
        task = asyncio.ensure_future(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)


async def test_a_read_past_its_timeout_refuses_its_batch_1013() -> None:
    """Security review M2: a connection that hangs (its statement timeout bounds only the server) fails its
    batch at `READ_TIMEOUT_S` instead of holding every connect behind it; the next check reads again. A 0 s
    timeout: already past when the held read starts, so nothing races."""
    source, spawn = FakeSource(), _Spawn()
    checks = SessionChecks(source.live_sessions, spawn, read_timeout_s=0)
    source.hold_sessions()
    pair = (uuid.uuid4(), uuid.uuid4())
    with capture_logs() as logs:
        for _ in range(2):
            with pytest.raises(SessionCheckError):
                await checks.live(*pair)
    failed = [e for e in logs if e["event"] == "live_session_check_failed"]
    assert [(e["exc_type"], e["sockets"]) for e in failed] == [("TimeoutError", 1)] * 2
    assert len(source.session_reads) == 2  # a read each: the first one's permit was given back
    source.release_sessions()
    await settle()
    assert not spawn.tasks


def test_batch_max_must_be_at_least_one() -> None:
    """Review NIT (both): with 0 no read would ever start and every check would wait forever."""
    with pytest.raises(ValueError, match="batch_max"):
        SessionChecks(FakeSource().live_sessions, _Spawn(), batch_max=0)
