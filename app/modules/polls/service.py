"""Polls (B34a): the current poll, and the admin's create, open, close and list; (B34b) the vote and the
voter's own choice. The admin routes
(`modules/admin/polls_router.py`) hold the Idempotency-Key and write the audit rows; these functions run
inside their transaction. Every time is the database clock (rule 2): `db_now_ms` after the poll row's lock,
and `guard_poll` stamps `opened_at` / `closed_at` itself.

Locks (plan D10): only the poll row (`FOR UPDATE` in open and close), outside the drop and payment lock
orders. Open closes an ended OPEN poll first (its row), so the one-OPEN index counts only a live one; of two
opens at once the second's update meets the index (23505) and is refused (409 `INVALID_STATE`).

The vote (B34b plan D4–D7), inside the route's transaction after its key: the poll's row read plainly and
the database clock → `core.polls.vote_refusal` (404 / 410) before any lock, so an ended poll's votes never
lock it; then the row `FOR SHARE` and the clock again, after the lock (rule 2) → the same rule → the option
must be the poll's (422) → the insert (`guard_poll_vote` is the backstop: its 55000 is 410, only the clock can
have moved; nothing inserted is 409 `ALREADY_VOTED`) → the statement limit, set only now (so it never caps the
insert's lock wait) → the poll's totals, read by id (a vote right before `ends_at` still answers its poll). No
audit row (the vote is private and the audit log permanent) and no `users` row lock.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import Row
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import to_ms
from app.core.hashchain import iso_ms
from app.core.polls import MAX_OPTIONS, MIN_OPTIONS, PollStatus, percents, status_at, vote_refusal
from app.modules.polls import repo
from app.shared.db import constraint_of, db_now_ms, sqlstate_of
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ids import uuid7

ADMIN_PAGE: Final = 20  # `GET /admin/polls`: the newest 20
MAX_SPAN: Final = timedelta(days=90)  # opens_at → ends_at (= migration 0026's CHECK)
READ_TIMEOUT_MS: Final = 2000  # the public read's statement limit, as `/winners`'
QUERY_CANCELED: Final = "57014"
_UNIQUE: Final = "23505"  # `polls_one_open`: another poll was opened at the same time
_CHECK: Final = "23514"  # `guard_poll`: the end passed between the check and the update
VOTE_READ_TIMEOUT_MS: Final = READ_TIMEOUT_MS  # B34b: the vote answer's read of the totals (57014 → 503)
_NOT_OPEN: Final = "55000"  # `guard_poll_vote`: the poll isn't open for votes (only the clock moved)
_FOREIGN_KEY: Final = "23503"
_OPTION_KEY: Final = "poll_votes_poll_id_option_id_fkey"  # 0026's composite key: an option of another poll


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
class Choice:
    """A player's own vote (`PollChoice`): only ever shown to that player (B34b plan D11)."""

    poll_id: uuid.UUID
    option_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class Voted:
    poll: Poll  # its totals with the vote counted
    choice: Choice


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


# ------------------------------------------------------------------ B34b: the vote and the voter's choice
def choice_body(choice: Choice) -> dict[str, str]:
    """The contract's `PollChoice`."""
    return {"pollId": str(choice.poll_id), "optionId": str(choice.option_id)}


def vote_body(voted: Voted) -> dict[str, Any]:
    """The vote's 201: `{poll, choice}`."""
    return {"poll": public_poll(voted.poll), "choice": choice_body(voted.choice)}


def _unknown() -> ProblemError:
    return ProblemError(ErrorCode.NOT_FOUND, 404, "no such poll")


def _poll_closed() -> ProblemError:
    return ProblemError(ErrorCode.POLL_CLOSED, 410, "voting in this poll has ended")


def _other_option() -> ProblemError:
    detail = "this option isn't one of the poll's"
    return ProblemError(
        ErrorCode.VALIDATION,
        422,
        detail,
        errors=[{"loc": ["body", "optionId"], "msg": detail, "type": "poll.option"}],
    )


def _check(row: Row[Any] | None, now: datetime) -> Row[Any]:
    """`core.polls.vote_refusal` at `now` (the database clock): 404 or 410, else the row."""
    if row is None:
        raise _unknown()
    refusal = vote_refusal(
        row.status,
        opened=row.opened_at is not None,
        opens_at_ms=to_ms(row.opens_at),
        ends_at_ms=to_ms(row.ends_at),
        now_ms=to_ms(now),
    )
    if refusal == "NOT_FOUND":
        raise _unknown()
    if refusal == "POLL_CLOSED":
        raise _poll_closed()
    return row


async def vote(conn: AsyncConnection, poll_id: uuid.UUID, option_id: uuid.UUID, user_id: uuid.UUID) -> Voted:
    """One vote per player per poll (module docstring for the order). Raises `ProblemError` 404, 410, 422 or
    409 `ALREADY_VOTED`; a 57014 from the totals' read leaves as a `DBAPIError` for the route (503)."""
    _check(await repo.get(conn, poll_id), await db_now_ms(conn))  # before any lock
    row = _check(await repo.share(conn, poll_id), await db_now_ms(conn))  # the clock after the lock (rule 2)
    if not await repo.has_option(conn, poll_id, option_id):
        raise _other_option()
    try:
        inserted = await repo.insert_vote(conn, poll_id, option_id, user_id)
    except DBAPIError as exc:
        if sqlstate_of(exc) == _NOT_OPEN:  # the guard: the clock passed `ends_at` since the check
            raise _poll_closed() from None
        if sqlstate_of(exc) == _FOREIGN_KEY and constraint_of(exc) == _OPTION_KEY:  # pragma: no cover
            raise _other_option() from None  # the route's check decides first; any other key is a 500
        raise
    if not inserted:
        raise ProblemError(ErrorCode.ALREADY_VOTED, 409, "you already voted in this poll")
    await repo.limit_statements(conn, VOTE_READ_TIMEOUT_MS)  # after the insert (B34a concurrency NIT 1)
    (poll,) = await _with_options(conn, [row])  # by id: the totals with this vote, as the public read shows
    return Voted(poll=poll, choice=Choice(poll_id=poll_id, option_id=option_id))


async def open_poll_choice(conn: AsyncConnection, user_id: uuid.UUID, now: datetime) -> Choice | None:
    """`Me.openPollChoice`: the caller's vote in the poll `GET /polls/current` shows at `now` (OPEN and inside
    its times; `now` is `GET /me`'s one database clock reading), or None; one statement on the primary key
    `(poll_id, user_id)`."""
    row = await repo.open_choice(conn, user_id, now)
    return None if row is None else Choice(poll_id=row.poll_id, option_id=row.option_id)
