"""Connect-time session checks, batched (B21g; B21a security-privacy MINOR 3).

The hub checks every socket's session when it connects (`Hub.admit`). One `live_sessions` read per socket, on
the 2 session permits, made a 5,000-socket connect storm ~20× slower (28 Nov 2026: p95 515 → 10,095 ms). Here
a check joins a batch instead, and one `live_sessions(pairs)` read answers the whole batch.

- **The window is the read in flight** (group commit). An idle gateway reads at the event loop's next pass
  (no timer, so a lone connect waits no longer than before; the checks that arrived with it join it); while a
  read runs, every check that arrives waits for the next read, which starts as soon as it ends. A storm costs
  one read per read time, not one per socket. At most `BATCH_MAX` pairs per read; the rest wait for the next.
- **Never an older answer.** A read takes its pairs when it starts, and answers only the checks waiting then:
  a check that arrives during a read waits for the next one, even for the same pair, so a session revoked or
  ended before its ticket was redeemed is refused (4401), as with one read per socket.
- **Each socket on its own pair.** `live_sessions` answers with session ids, so a read never holds one session
  id with two user ids: the second pair waits for the next read (otherwise `(S, B)` would pass on `(S, A)`).
- **One read at a time**, so the recheck (`Hub.recheck_sessions`, one read for every socket already) always
  has the other session permit (`source.SESSION_READS`): a connect storm never delays closing a revoked one.
- **A failed read** refuses every check in it (`SessionCheckError`: the hub answers 1013), logged once; the
  next check reads again. So does a read past `READ_TIMEOUT_S` (security review M2): the gateway's
  `statement_timeout` bounds only the server, and a connection that hangs would otherwise hold every connect
  behind it until TCP gives up. The read runs as the hub's task, not a waiter's: a waiter that is cancelled
  (its socket's task) drops out alone. `close()` (shutdown) refuses everyone still waiting, the batch whose
  read was scheduled but hasn't started included (review M1: cancelling a task before its first step never
  runs its `finally`).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any, Final

from app.shared.errors import safe_error_fields
from app.shared.logging import get_logger

log = get_logger(__name__)

BATCH_MAX: Final = 500  # pairs per read: bounds the statement (`id = ANY(:ids)`, then `active_user_ids`)
READ_TIMEOUT_S: Final = 20.0  # above a new connection (10 s, `db.create_engine`) and two 5 s statements

Pair = tuple[uuid.UUID, uuid.UUID]  # (session id, user id)
Read = Callable[[set[Pair]], Awaitable[set[uuid.UUID]]]  # the live session ids among the pairs
Waiter = tuple[Pair, asyncio.Future[bool]]


class SessionCheckError(Exception):
    """The batch's read failed, or the hub is shutting down: the socket is refused with 1013 (try again)."""


class SessionChecks:
    def __init__(
        self,
        read: Read,
        spawn: Callable[[Coroutine[Any, Any, None]], None],
        *,
        batch_max: int = BATCH_MAX,
        read_timeout_s: float = READ_TIMEOUT_S,
    ) -> None:
        if batch_max < 1:  # else no read would ever start, and every check would wait forever
            raise ValueError("batch_max must be at least 1")
        self._read = read
        self._spawn = spawn  # the hub's: its tasks are cancelled at shutdown
        self._batch_max = batch_max
        self._read_timeout_s = read_timeout_s
        self._waiting: list[Waiter] = []
        self._inflight: list[Waiter] = []  # the batch being read (or about to be)
        self._reading = False  # a read is in flight
        self._scheduled = False  # the next read starts at the loop's next pass
        self._closed = False

    async def live(self, session_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """Whether the session is live and belongs to `user_id`, from a read that began after this call.
        Raises `SessionCheckError` when that read failed or the hub is shutting down."""
        if self._closed:
            raise SessionCheckError
        answer: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._waiting.append(((session_id, user_id), answer))
        self._kick()
        return await answer

    def close(self) -> None:
        """Shutdown: refuse every check still waiting or in the batch being read, and every later one (the
        read's task is the hub's, cancelled next)."""
        self._closed = True
        waiting, self._waiting = self._waiting, []
        _refuse(waiting)
        _refuse(self._inflight)

    def _kick(self) -> None:
        if self._reading or self._scheduled or self._closed:
            return
        self._scheduled = True
        asyncio.get_running_loop().call_soon(self._start)

    def _start(self) -> None:
        self._scheduled = False
        if self._closed or self._reading:
            return
        batch: list[Waiter] = []
        later: list[Waiter] = []
        owner: dict[uuid.UUID, uuid.UUID] = {}  # session id → the user id this read asks it for
        for waiter in self._waiting:
            (session_id, user_id), answer = waiter
            if answer.done():  # cancelled while waiting
                continue
            if len(batch) >= self._batch_max or owner.setdefault(session_id, user_id) != user_id:
                later.append(waiter)
            else:
                batch.append(waiter)
        self._waiting = later
        if not batch:
            return
        self._reading = True
        self._inflight = batch
        self._spawn(self._run(batch))

    async def _run(self, batch: list[Waiter]) -> None:
        try:
            async with asyncio.timeout(self._read_timeout_s):
                live = await self._read({pair for pair, _ in batch})
        except Exception as exc:  # TimeoutError too
            sockets = sum(not answer.done() for _, answer in batch)  # those still waiting
            log.warning(
                "live_session_check_failed", check="connect", sockets=sockets, **safe_error_fields(exc)
            )
        else:
            for (session_id, _), answer in batch:
                if not answer.done():
                    answer.set_result(session_id in live)
        finally:
            _refuse(batch)  # the read failed or was cancelled (shutdown): nobody waits forever
            self._inflight = []
            self._reading = False
            if self._waiting:
                self._kick()


def _refuse(waiters: list[Waiter]) -> None:
    for _, answer in waiters:
        if not answer.done():
            answer.set_exception(SessionCheckError())
