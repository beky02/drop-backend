"""Polls (B34a): the current poll, and the admin's create, open, close and list. The admin routes
(`modules/admin/polls_router.py`) hold the Idempotency-Key and write the audit rows; these functions run
inside their transaction. Every time is the database clock (rule 2): `db_now_ms` after the poll row's lock,
and `guard_poll` stamps `opened_at` / `closed_at` itself.

Locks (plan D10): only the poll row (`FOR UPDATE` in open and close), outside the drop and payment lock
orders. Open closes an ended OPEN poll first (its row), so the one-OPEN index counts only a live one; of two
opens at once the second's update meets the index (23505) and is refused (409 `INVALID_STATE`).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import Row
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import to_ms
from app.core.hashchain import iso_ms
from app.core.polls import MAX_OPTIONS, MIN_OPTIONS, PollStatus, percents, status_at
from app.modules.polls import repo
from app.shared.db import db_now_ms, sqlstate_of
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ids import uuid7

ADMIN_PAGE: Final = 20  # `GET /admin/polls`: the newest 20
MAX_SPAN: Final = timedelta(days=90)  # opens_at → ends_at (= migration 0026's CHECK)
READ_TIMEOUT_MS: Final = 2000  # the public read's statement limit, as `/winners`'
QUERY_CANCELED: Final = "57014"
_UNIQUE: Final = "23505"  # `polls_one_open`: another poll was opened at the same time
_CHECK: Final = "23514"  # `guard_poll`: the end passed between the check and the update


@dataclass(frozen=True, slots=True)
class OptionTotal:
    id: uuid.UUID
    label: str
    votes: int


@dataclass(frozen=True, slots=True)
class Poll:
    """A poll with its options in order and their counts. `status` is the stored one: `status_at` says how the
    API shows it (an OPEN poll past its end reads CLOSED)."""

    id: uuid.UUID
    title: str
    status: PollStatus
    opens_at: datetime
    ends_at: datetime
    opened_at: datetime | None
    closed_at: datetime | None
    created_by: uuid.UUID
    created_at: datetime
    options: tuple[OptionTotal, ...]

    @property
    def total_votes(self) -> int:
        return sum(o.votes for o in self.options)

    def status_at(self, now: datetime) -> PollStatus:
        return status_at(self.status, ends_at_ms=to_ms(self.ends_at), now_ms=to_ms(now))


@dataclass(frozen=True, slots=True)
class PollSpec:
    title: str
    opens_at: datetime  # millisecond-aligned UTC
    ends_at: datetime
    labels: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Opened:
    poll: Poll
    ended: tuple[Poll, ...]  # OPEN polls past their end, closed first (plan D5)
    now: datetime


@dataclass(frozen=True, slots=True)
class Closed:
    poll: Poll
    from_status: PollStatus
    now: datetime


def public_poll(poll: Poll) -> dict[str, Any]:
    """The contract's `Poll`: totals only, never who voted (plan D1)."""
    shares = percents([o.votes for o in poll.options])
    return {
        "id": str(poll.id),
        "title": poll.title,
        "endsAt": iso_ms(poll.ends_at),
        "totalVotes": poll.total_votes,
        "options": [
            {"id": str(o.id), "label": o.label, "votes": o.votes, "percent": share}
            for o, share in zip(poll.options, shares, strict=True)
        ],
    }


async def _with_options(conn: AsyncConnection, rows: Sequence[Row[Any]]) -> list[Poll]:
    by_poll: dict[uuid.UUID, list[OptionTotal]] = {r.id: [] for r in rows}
    for o in await repo.options(conn, list(by_poll)):
        by_poll[o.poll_id].append(OptionTotal(id=o.id, label=o.label, votes=int(o.votes)))
    return [_poll(r, by_poll[r.id]) for r in rows]


def _poll(row: Row[Any], options: Iterable[OptionTotal]) -> Poll:
    return Poll(
        id=row.id,
        title=row.title,
        status=row.status,
        opens_at=row.opens_at,
        ends_at=row.ends_at,
        opened_at=row.opened_at,
        closed_at=row.closed_at,
        created_by=row.created_by,
        created_at=row.created_at,
        options=tuple(options),
    )


async def current_poll(conn: AsyncConnection) -> Poll | None:
    """The poll `GET /polls/current` shows: OPEN and inside its times by the database clock, or None."""
    row = await repo.current(conn)
    if row is None:
        return None
    (poll,) = await _with_options(conn, [row])
    return poll


async def current_body(conn: AsyncConnection) -> dict[str, Any] | None:
    """`GET /polls/current`'s `poll`, under the read's statement limit (57014 → the route's 503)."""
    await repo.limit_statements(conn, READ_TIMEOUT_MS)
    poll = await current_poll(conn)
    return None if poll is None else public_poll(poll)


async def newest(conn: AsyncConnection, limit: int = ADMIN_PAGE) -> list[Poll]:
    """The newest polls first, with their totals (`GET /admin/polls`)."""
    return await _with_options(conn, await repo.newest(conn, limit))


def _invalid_end(detail: str) -> ProblemError:
    return ProblemError(
        ErrorCode.VALIDATION,
        422,
        detail,
        errors=[{"loc": ["body", "endsAt"], "msg": detail, "type": "poll.ends_at"}],
    )


async def create(conn: AsyncConnection, spec: PollSpec, created_by: uuid.UUID) -> Poll:
    """A DRAFT with its options in order. `endsAt` must be after the database clock (422); the schema checked
    the rest (plan D7), and 0026's CHECKs hold the same bounds."""
    if not MIN_OPTIONS <= len(spec.labels) <= MAX_OPTIONS:  # pragma: no cover - the schema's bound
        raise ValueError("2 to 6 options")
    if not spec.opens_at < spec.ends_at <= spec.opens_at + MAX_SPAN:  # pragma: no cover - the schema's bound
        raise ValueError("opens_at < ends_at <= opens_at + 90 days")
    now = await db_now_ms(conn)
    if spec.ends_at <= now:
        raise _invalid_end("endsAt must be after the server's clock")
    poll_id = uuid7()
    row = await repo.insert(conn, poll_id, spec.title, spec.opens_at, spec.ends_at, created_by)
    options = []
    for position, label in enumerate(spec.labels, start=1):
        option_id = uuid7()
        await repo.insert_option(conn, option_id, poll_id, label, position)
        options.append(OptionTotal(id=option_id, label=label, votes=0))
    return _poll(row, options)


def _state(detail: str) -> ProblemError:
    return ProblemError(ErrorCode.INVALID_STATE, 409, detail)


async def _locked(conn: AsyncConnection, poll_id: uuid.UUID) -> tuple[Row[Any], datetime]:
    row = await repo.lock(conn, poll_id)
    if row is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such poll")
    return row, await db_now_ms(conn)  # after the lock (rule 2)


async def open_poll(conn: AsyncConnection, poll_id: uuid.UUID) -> Opened:
    """DRAFT → OPEN (plan D5, D6): only before its end, and while no other poll is OPEN and not ended. An OPEN
    poll past its end is closed first (`ended`), so the one-OPEN index counts only a live one."""
    row, now = await _locked(conn, poll_id)
    if row.status != "DRAFT":
        raise _state("only a DRAFT poll can be opened")
    if row.ends_at <= now:
        raise _state("the poll's endsAt has passed: make a new poll")
    ended = await _with_options(conn, await repo.close_ended(conn, now))
    if await repo.another_open(conn, poll_id, now):
        raise _state("another poll is open: close it first")
    try:
        opened = await repo.set_status(conn, poll_id, "OPEN")
    except IntegrityError as exc:
        if sqlstate_of(exc) == _UNIQUE:
            raise _state("another poll is open: close it first") from None
        if sqlstate_of(exc) == _CHECK:
            raise _state("the poll's endsAt has passed: make a new poll") from None
        raise
    (poll,) = await _with_options(conn, [opened])
    return Opened(poll=poll, ended=tuple(ended), now=now)


async def close_poll(conn: AsyncConnection, poll_id: uuid.UUID) -> Closed:
    """DRAFT or OPEN → CLOSED (plan D6); `guard_poll` stamps `closed_at` = the earlier of the database clock
    and `ends_at`. A CLOSED poll → 409. Votes are kept."""
    row, now = await _locked(conn, poll_id)
    if row.status == "CLOSED":
        raise _state("the poll is already closed")
    closed = await repo.set_status(conn, poll_id, "CLOSED")
    (poll,) = await _with_options(conn, [closed])
    return Closed(poll=poll, from_status=row.status, now=now)
