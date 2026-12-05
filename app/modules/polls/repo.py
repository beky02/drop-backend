"""SQL for `polls`, `poll_options` and `poll_votes` (owned here, migration 0026). Fixed statements only
(B608).

Every time is the database clock: the current poll is chosen by `clock_timestamp()` read once per statement
(a materialised CTE, so one statement never sees two clocks); an open passes its one post-lock reading
(`:now`) to both of its checks; `guard_poll` stamps `opened_at` / `closed_at` itself. Counts are one grouped
read per option: an index-only scan of `poll_votes (poll_id, option_id)` (plan D3). No statement here
returns a voter's id; B34b's vote writes the caller's own, and `open_choice` reads only the caller's own
vote, by the primary key `(poll_id, user_id)`, at the caller's database clock reading.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

# Every statement is one literal (no SQL built from strings: S608); the poll's columns, in each
_CURRENT: Final = text(
    "WITH c AS MATERIALIZED (SELECT clock_timestamp() AS now) "
    "SELECT p.id, p.title, p.status, p.opens_at, p.ends_at, p.opened_at, p.closed_at, p.created_by, "
    "p.created_at "
    "FROM polls p, c WHERE p.status = 'OPEN' AND p.opens_at <= c.now AND c.now < p.ends_at"
)
_OPTIONS: Final = text(
    "SELECT o.poll_id, o.id, o.label, "
    "(SELECT count(*) FROM poll_votes v WHERE v.poll_id = o.poll_id AND v.option_id = o.id) AS votes "
    "FROM poll_options o WHERE o.poll_id = ANY(:ids) ORDER BY o.poll_id, o.position"
)
_NEWEST: Final = text(
    "SELECT id, title, status, opens_at, ends_at, opened_at, closed_at, created_by, created_at "
    "FROM polls ORDER BY created_at DESC, id DESC LIMIT :n"
)
_LOCK: Final = text(
    "SELECT id, title, status, opens_at, ends_at, opened_at, closed_at, created_by, created_at "
    "FROM polls WHERE id = :id FOR UPDATE"
)
_INSERT: Final = text(
    "INSERT INTO polls (id, title, opens_at, ends_at, created_by) VALUES (:id, :title, :opens, :ends, :by) "
    "RETURNING id, title, status, opens_at, ends_at, opened_at, closed_at, created_by, created_at"
)
_INSERT_OPTION: Final = text(
    "INSERT INTO poll_options (id, poll_id, label, position) VALUES (:id, :poll, :label, :position)"
)
_SET_STATUS: Final = text(
    "UPDATE polls SET status = :status WHERE id = :id "
    "RETURNING id, title, status, opens_at, ends_at, opened_at, closed_at, created_by, created_at"
)
# An OPEN poll whose end has passed by the open's own clock read (plan D5; `:now`, read after the target's
# lock, so it and `_OPEN_NOW` see one instant: concurrency review NIT 1); `guard_poll` closes it at its end
_CLOSE_ENDED: Final = text(
    "UPDATE polls p SET status = 'CLOSED' WHERE p.status = 'OPEN' AND p.ends_at <= :now "
    "RETURNING p.id, p.title, p.status, p.opens_at, p.ends_at, p.opened_at, p.closed_at, p.created_by, "
    "p.created_at"
)
_OPEN_NOW: Final = text(
    "SELECT p.id FROM polls p WHERE p.status = 'OPEN' AND :now < p.ends_at AND p.id <> :id"
)
_STATEMENT_TIMEOUT: Final = text("SELECT set_config('statement_timeout', :ms, true)")
# B34b: the vote. The poll's row read plainly (before any lock: an ended poll's votes never lock it), then
# `FOR SHARE` (an admin's close or open takes `FOR UPDATE`, so it waits for the vote, or the vote sees it)
_GET: Final = text(
    "SELECT id, title, status, opens_at, ends_at, opened_at, closed_at, created_by, created_at "
    "FROM polls WHERE id = :id"
)
_SHARE: Final = text(
    "SELECT id, title, status, opens_at, ends_at, opened_at, closed_at, created_by, created_at "
    "FROM polls WHERE id = :id FOR SHARE"
)
_HAS_OPTION: Final = text("SELECT 1 FROM poll_options WHERE poll_id = :poll AND id = :option")
# `guard_poll_vote` runs first (BEFORE INSERT, before the conflict check): 55000 outside the poll's times;
# then a second vote by the same player inserts nothing (the primary key)
_VOTE: Final = text(
    "INSERT INTO poll_votes (poll_id, option_id, user_id) VALUES (:poll, :option, :user) "
    "ON CONFLICT (poll_id, user_id) DO NOTHING RETURNING option_id"
)
# `GET /me`'s `openPollChoice`: the caller's vote in the poll `_CURRENT` would pick at `:now` (`/me`'s one
# database clock reading: the poll's times are whole milliseconds, so the floored reading decides as the
# clock does), by the primary key
_OPEN_CHOICE: Final = text(
    "SELECT v.poll_id, v.option_id FROM polls p "
    "JOIN poll_votes v ON v.poll_id = p.id AND v.user_id = :user "
    "WHERE p.status = 'OPEN' AND p.opens_at <= :now AND :now < p.ends_at"
)


async def current(conn: AsyncConnection) -> Row[Any] | None:
    """The OPEN poll inside its times now (at most one: `polls_one_open`)."""
    return (await conn.execute(_CURRENT)).first()


async def options(conn: AsyncConnection, poll_ids: Sequence[uuid.UUID]) -> list[Row[Any]]:
    """Each poll's options in order, with their vote counts."""
    if not poll_ids:
        return []
    return list((await conn.execute(_OPTIONS, {"ids": list(poll_ids)})).all())


async def newest(conn: AsyncConnection, limit: int) -> list[Row[Any]]:
    return list((await conn.execute(_NEWEST, {"n": limit})).all())


async def lock(conn: AsyncConnection, poll_id: uuid.UUID) -> Row[Any] | None:
    return (await conn.execute(_LOCK, {"id": poll_id})).first()


async def insert(
    conn: AsyncConnection,
    poll_id: uuid.UUID,
    title: str,
    opens_at: datetime,
    ends_at: datetime,
    created_by: uuid.UUID,
) -> Row[Any]:
    params = {"id": poll_id, "title": title, "opens": opens_at, "ends": ends_at, "by": created_by}
    return (await conn.execute(_INSERT, params)).one()


async def insert_option(
    conn: AsyncConnection, option_id: uuid.UUID, poll_id: uuid.UUID, label: str, position: int
) -> None:
    params = {"id": option_id, "poll": poll_id, "label": label, "position": position}
    await conn.execute(_INSERT_OPTION, params)


async def set_status(conn: AsyncConnection, poll_id: uuid.UUID, status: str) -> Row[Any]:
    """`guard_poll` checks the move and stamps `opened_at` / `closed_at` by the database clock."""
    return (await conn.execute(_SET_STATUS, {"status": status, "id": poll_id})).one()


async def close_ended(conn: AsyncConnection, now: datetime) -> list[Row[Any]]:
    return list((await conn.execute(_CLOSE_ENDED, {"now": now})).all())


async def another_open(conn: AsyncConnection, poll_id: uuid.UUID, now: datetime) -> bool:
    """Another poll is OPEN and not ended at `now` (the database clock, read by the caller)."""
    return (await conn.execute(_OPEN_NOW, {"id": poll_id, "now": now})).first() is not None


async def limit_statements(conn: AsyncConnection, timeout_ms: int) -> None:
    """Every later statement of the caller's transaction may run for `timeout_ms` at most (57014 after)."""
    await conn.execute(_STATEMENT_TIMEOUT, {"ms": str(int(timeout_ms))})


async def get(conn: AsyncConnection, poll_id: uuid.UUID) -> Row[Any] | None:
    """The poll's row, unlocked."""
    return (await conn.execute(_GET, {"id": poll_id})).first()


async def share(conn: AsyncConnection, poll_id: uuid.UUID) -> Row[Any] | None:
    """The poll's row `FOR SHARE`, until the transaction ends."""
    return (await conn.execute(_SHARE, {"id": poll_id})).first()


async def has_option(conn: AsyncConnection, poll_id: uuid.UUID, option_id: uuid.UUID) -> bool:
    return (await conn.execute(_HAS_OPTION, {"poll": poll_id, "option": option_id})).first() is not None


async def insert_vote(
    conn: AsyncConnection, poll_id: uuid.UUID, option_id: uuid.UUID, user_id: uuid.UUID
) -> bool:
    """True if the vote went in; False if this player had voted in the poll already (nothing changed)."""
    params = {"poll": poll_id, "option": option_id, "user": user_id}
    return (await conn.execute(_VOTE, params)).first() is not None


async def open_choice(conn: AsyncConnection, user_id: uuid.UUID, now: datetime) -> Row[Any] | None:
    """The caller's `(poll_id, option_id)` in the poll current at `now` (the database clock), or None."""
    return (await conn.execute(_OPEN_CHOICE, {"user": user_id, "now": now})).first()
