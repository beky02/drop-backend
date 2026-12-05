"""B34a: migration 0026 (plan D8; criteria 4b, 5's first sentence). The tables' CHECKs, the one-OPEN index,
`guard_poll`, the insert-only `poll_options` and `poll_votes` with their guards, the keys B34b relies on, the
grants; then the downgrade and its refusal on the migration database. Ended or not-yet-open polls are made by
moving their times as the superuser (`tests/_polls.py`), never by waiting."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.shared.db import db_now_ms, sqlstate_of
from app.shared.ids import uuid7
from tests._db import DbUrls, alembic_config, insert_user
from tests._polls import end_poll, insert_poll, move_times, vote

pytestmark = pytest.mark.slow

BEFORE = "0025_product_kinds"
POLLS = "0026_polls"


async def _run(engine: AsyncEngine, sql: str, params: dict[str, Any] | None = None) -> Any:
    async with engine.begin() as conn:
        return await conn.execute(text(sql), params or {})


async def _refused(
    engine: AsyncEngine, sql: str, params: dict[str, Any] | None = None
) -> tuple[str | None, str]:
    with pytest.raises(DBAPIError) as err:
        await _run(engine, sql, params)
    return sqlstate_of(err.value), str(err.value)


async def _draft(engine: AsyncEngine, **kwargs: Any) -> tuple[uuid.UUID, list[uuid.UUID]]:
    async with engine.begin() as conn:
        return await insert_poll(conn, **kwargs)


async def _open(engine: AsyncEngine, **kwargs: Any) -> tuple[uuid.UUID, list[uuid.UUID]]:
    poll_id, options = await _draft(engine, **kwargs)
    await _run(engine, "UPDATE polls SET status = 'OPEN' WHERE id = :id", {"id": poll_id})
    return poll_id, options


async def _row(engine: AsyncEngine, poll_id: uuid.UUID) -> Any:
    async with engine.connect() as conn:
        return (await conn.execute(text("SELECT * FROM polls WHERE id = :id"), {"id": poll_id})).one()


async def _now(engine: AsyncEngine) -> Any:
    async with engine.connect() as conn:
        return await db_now_ms(conn)


# ---------------------------------------------------------------- polls
async def test_one_open_poll_at_a_time(app_engine: AsyncEngine) -> None:
    """Criterion 4b in the database: `polls_one_open`."""
    await _open(app_engine)
    second, _ = await _draft(app_engine)
    state, message = await _refused(
        app_engine, "UPDATE polls SET status = 'OPEN' WHERE id = :id", {"id": second}
    )
    assert state == "23505" and "polls_one_open" in message
    assert (await _row(app_engine, second)).status == "DRAFT"


async def test_opening_and_closing_are_stamped_by_the_database_clock(app_engine: AsyncEngine) -> None:
    poll_id, _ = await _draft(app_engine)
    assert (await _row(app_engine, poll_id)).opened_at is None
    before = await _now(app_engine)
    # the app sets the status only; the guard stamps the times (what the app sends for them is overwritten)
    await _run(app_engine, "UPDATE polls SET status = 'OPEN' WHERE id = :id", {"id": poll_id})
    opened = await _row(app_engine, poll_id)
    assert opened.status == "OPEN" and before <= opened.opened_at <= await _now(app_engine)
    assert opened.closed_at is None
    await _run(app_engine, "UPDATE polls SET status = 'CLOSED' WHERE id = :id", {"id": poll_id})
    closed = await _row(app_engine, poll_id)
    assert closed.opened_at == opened.opened_at and opened.opened_at <= closed.closed_at < closed.ends_at


async def test_an_ended_poll_closes_at_its_end(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    poll_id, _ = await _open(app_engine)
    await end_poll(clean_db.admin, poll_id, await _now(app_engine))
    await _run(app_engine, "UPDATE polls SET status = 'CLOSED' WHERE id = :id", {"id": poll_id})
    row = await _row(app_engine, poll_id)
    assert row.closed_at == row.ends_at  # the earlier of the clock and the end


async def test_a_poll_past_its_end_is_never_opened(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    poll_id, _ = await _draft(app_engine)
    await end_poll(clean_db.admin, poll_id, await _now(app_engine))
    state, message = await _refused(
        app_engine, "UPDATE polls SET status = 'OPEN' WHERE id = :id", {"id": poll_id}
    )
    assert state == "23514" and "past its end" in message


async def test_a_poll_s_birth_is_the_database_clock(app_engine: AsyncEngine) -> None:
    """Concurrency review NIT 3: `created_at` orders `GET /admin/polls`; the insert's own value is ignored."""
    before = await _now(app_engine)
    sql = (
        "INSERT INTO polls (id, title, opens_at, ends_at, created_by, created_at) VALUES (:id, 'x', "
        "date_trunc('milliseconds', now()), date_trunc('milliseconds', now()) + interval '1 day', :by, "
        "'2001-01-01T00:00:00Z')"
    )
    poll_id = uuid7()
    await _run(app_engine, sql, {"id": poll_id, "by": uuid7()})
    assert (await _row(app_engine, poll_id)).created_at >= before


async def test_a_draft_can_be_set_aside(app_engine: AsyncEngine) -> None:
    poll_id, _ = await _draft(app_engine)
    await _run(app_engine, "UPDATE polls SET status = 'CLOSED' WHERE id = :id", {"id": poll_id})
    row = await _row(app_engine, poll_id)
    assert row.status == "CLOSED" and row.opened_at is None and row.closed_at is not None


@pytest.mark.parametrize(
    ("start", "to"),
    [("OPEN", "DRAFT"), ("CLOSED", "OPEN"), ("CLOSED", "DRAFT"), ("OPEN", "OPEN"), ("DRAFT", "DRAFT")],
)
async def test_a_poll_moves_forward_only(app_engine: AsyncEngine, start: str, to: str) -> None:
    poll_id, _ = await _draft(app_engine)
    if start in ("OPEN", "CLOSED"):
        await _run(app_engine, "UPDATE polls SET status = 'OPEN' WHERE id = :id", {"id": poll_id})
    if start == "CLOSED":
        await _run(app_engine, "UPDATE polls SET status = 'CLOSED' WHERE id = :id", {"id": poll_id})
    state, message = await _refused(
        app_engine, "UPDATE polls SET status = :s WHERE id = :id", {"s": to, "id": poll_id}
    )
    assert state == "23514" and "only" in message


async def test_a_poll_is_born_a_draft_and_never_changes_or_goes(
    app_engine: AsyncEngine, migrator_engine: AsyncEngine
) -> None:
    born_open = (
        "INSERT INTO polls (id, title, status, opens_at, ends_at, opened_at, created_by) "
        "VALUES (:id, 'x', 'OPEN', date_trunc('milliseconds', now()), "
        "date_trunc('milliseconds', now()) + interval '1 day', date_trunc('milliseconds', now()), :by)"
    )
    state, message = await _refused(app_engine, born_open, {"id": uuid7(), "by": uuid7()})
    assert state == "23514" and "made a DRAFT" in message
    poll_id, _ = await _draft(app_engine)
    for column in ("title", "opens_at", "ends_at", "created_by", "created_at"):  # the app has no grant at all
        state, _ = await _refused(
            app_engine, f"UPDATE polls SET {column} = {column} WHERE id = :id", {"id": poll_id}
        )
        assert state == "42501", column
    # the owner: the guard refuses (its times never change, a poll is never removed, never truncated)
    state, message = await _refused(
        migrator_engine,
        "UPDATE polls SET ends_at = ends_at + interval '1 hour' WHERE id = :id",
        {"id": poll_id},
    )
    assert state == "23514" and "never change" in message
    state, message = await _refused(migrator_engine, "DELETE FROM polls WHERE id = :id", {"id": poll_id})
    assert state == "42501" and "never removed" in message
    state, message = await _refused(migrator_engine, "TRUNCATE polls CASCADE")
    assert state == "42501" and "append-only" in message
    for sql in ("DELETE FROM polls", "TRUNCATE polls"):  # no grant for the app
        assert (await _refused(app_engine, sql))[0] == "42501"


DAY = timedelta(days=1)
ZERO = timedelta(0)


@pytest.mark.parametrize(
    ("title", "opens", "ends"),
    [
        ("", ZERO, DAY),
        ("x" * 121, ZERO, DAY),
        ("two\nlines", ZERO, DAY),
        ("a\u2028b", ZERO, DAY),
        ("tab\there", ZERO, DAY),
        ("ok", ZERO, ZERO),  # opens_at = ends_at
        ("ok", DAY, ZERO),  # ends before it opens
        ("ok", ZERO, timedelta(hours=2160, milliseconds=1)),  # more than 90 days of 24 h (0026's 2160 hours)
    ],
)
async def test_poll_checks(app_engine: AsyncEngine, title: str, opens: timedelta, ends: timedelta) -> None:
    sql = (
        "INSERT INTO polls (id, title, opens_at, ends_at, created_by) VALUES (:id, :t, "
        "date_trunc('milliseconds', now()) + :o, date_trunc('milliseconds', now()) + :e, :by)"
    )
    state, _ = await _refused(
        app_engine, sql, {"id": uuid7(), "t": title, "o": opens, "e": ends, "by": uuid7()}
    )
    assert state == "23514"


async def test_ninety_days_and_120_characters_fit(app_engine: AsyncEngine) -> None:
    await _draft(app_engine, title="x" * 120, opens_in=timedelta(0), ends_in=timedelta(hours=2160))


async def test_times_are_kept_to_the_millisecond(app_engine: AsyncEngine) -> None:
    sql = (
        "INSERT INTO polls (id, title, opens_at, ends_at, created_by) VALUES (:id, 'x', "
        "now(), date_trunc('milliseconds', now()) + interval '1 day 1 microsecond', :by)"
    )
    state, _ = await _refused(app_engine, sql, {"id": uuid7(), "by": uuid7()})
    assert state == "23514"


# ---------------------------------------------------------------- options
@pytest.mark.parametrize(("label", "position"), [("", 1), ("x" * 121, 1), ("a\nb", 1), ("ok", 0), ("ok", 7)])
async def test_option_checks(app_engine: AsyncEngine, label: str, position: int) -> None:
    poll_id, _ = await _draft(app_engine, labels=())
    sql = "INSERT INTO poll_options (id, poll_id, label, position) VALUES (:id, :p, :l, :n)"
    state, _ = await _refused(app_engine, sql, {"id": uuid7(), "p": poll_id, "l": label, "n": position})
    assert state == "23514"


async def test_one_option_per_position(app_engine: AsyncEngine) -> None:
    poll_id, _ = await _draft(app_engine)
    sql = "INSERT INTO poll_options (id, poll_id, label, position) VALUES (:id, :p, 'Again', 1)"
    assert (await _refused(app_engine, sql, {"id": uuid7(), "p": poll_id}))[0] == "23505"


@pytest.mark.parametrize("status", ["OPEN", "CLOSED"])
async def test_options_go_into_a_draft_only(app_engine: AsyncEngine, status: str) -> None:
    """Options never change once a poll is OPEN (spec §5)."""
    poll_id, _ = await _open(app_engine)
    if status == "CLOSED":
        await _run(app_engine, "UPDATE polls SET status = 'CLOSED' WHERE id = :id", {"id": poll_id})
    sql = "INSERT INTO poll_options (id, poll_id, label, position) VALUES (:id, :p, 'Late', 4)"
    state, message = await _refused(app_engine, sql, {"id": uuid7(), "p": poll_id})
    assert state == "23514" and "DRAFT poll only" in message


@pytest.mark.parametrize("table", ["poll_options", "poll_votes"])
async def test_options_and_votes_are_insert_only(
    app_engine: AsyncEngine, migrator_engine: AsyncEngine, table: str
) -> None:
    """Criterion 5 (first sentence): `poll_votes` refuses UPDATE and DELETE, as the app and as the owner; so
    do the options; neither can be truncated."""
    poll_id, options = await _open(app_engine)
    async with app_engine.begin() as conn:
        await vote(conn, poll_id, options[0])
    column = "option_id" if table == "poll_votes" else "label"
    for sql in (f"UPDATE {table} SET {column} = {column}", f"DELETE FROM {table}", f"TRUNCATE {table}"):
        state, message = await _refused(app_engine, sql)
        assert state == "42501" and "permission denied" in message, sql
        state, message = await _refused(
            migrator_engine, sql + (" CASCADE" if sql.startswith("TRUNCATE") else "")
        )
        assert state == "42501" and "append-only" in message, sql
    async with app_engine.connect() as conn:
        assert (
            await conn.execute(text(f"SELECT count(*) FROM {table} WHERE poll_id = :p"), {"p": poll_id})
        ).scalar_one()


# ---------------------------------------------------------------- votes (B34b's backstops)
async def _vote_refused(
    engine: AsyncEngine, poll_id: uuid.UUID, option_id: uuid.UUID
) -> tuple[str | None, str]:
    with pytest.raises(DBAPIError) as err:
        async with engine.begin() as conn:
            await vote(conn, poll_id, option_id)
    return sqlstate_of(err.value), str(err.value)


async def test_the_vote_guard(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    """A vote is taken only while the poll is OPEN and `opens_at <= clock_timestamp() < ends_at`."""
    draft, draft_options = await _draft(app_engine)
    assert (await _vote_refused(app_engine, draft, draft_options[0]))[0] == "55000"
    now = await _now(app_engine)
    later, later_options = await _open(app_engine)
    await move_times(
        clean_db.admin, later, opens_at=now + timedelta(hours=1), ends_at=now + timedelta(days=1)
    )
    state, message = await _vote_refused(app_engine, later, later_options[0])  # not open yet
    assert state == "55000" and "not open for votes" in message
    await end_poll(clean_db.admin, later, now)
    assert (await _vote_refused(app_engine, later, later_options[0]))[0] == "55000"  # past its end
    await _run(app_engine, "UPDATE polls SET status = 'CLOSED' WHERE id = :id", {"id": later})
    live, live_options = await _open(app_engine)
    async with app_engine.begin() as conn:
        user_id = await insert_user(conn)
        await conn.execute(  # the time the insert says is ignored: the database clock
            text(
                "INSERT INTO poll_votes (poll_id, option_id, user_id, created_at) "
                "VALUES (:p, :o, :u, '2001-01-01T00:00:00Z')"
            ),
            {"p": live, "o": live_options[1], "u": user_id},
        )
        stamped = (
            await conn.execute(text("SELECT created_at FROM poll_votes WHERE user_id = :u"), {"u": user_id})
        ).scalar_one()
    assert stamped >= now
    await _run(app_engine, "UPDATE polls SET status = 'CLOSED' WHERE id = :id", {"id": live})
    assert (await _vote_refused(app_engine, live, live_options[0]))[0] == "55000"  # closed


async def test_one_vote_per_player(app_engine: AsyncEngine) -> None:
    poll_id, options = await _open(app_engine)
    async with app_engine.begin() as conn:
        user_id = await vote(conn, poll_id, options[0])
    sql = "INSERT INTO poll_votes (poll_id, option_id, user_id) VALUES (:p, :o, :u)"
    for option_id in options:  # another option or the same one: never a second row
        state, message = await _refused(app_engine, sql, {"p": poll_id, "o": option_id, "u": user_id})
        assert state == "23505" and "poll_votes_pkey" in message


async def test_an_option_of_another_poll_is_refused(app_engine: AsyncEngine) -> None:
    poll_id, _ = await _open(app_engine)
    _, other_options = await _draft(app_engine)
    state, message = await _vote_refused(app_engine, poll_id, other_options[0])
    assert state == "23503" and "poll_votes_poll_id_option_id_fkey" in message


async def test_the_count_and_the_lookup_use_the_indexes(app_engine: AsyncEngine) -> None:
    """Plan D3 and B34b's `/me`: the count by (poll, option) and the lookup by (poll, user) are indexed."""
    async with app_engine.connect() as conn:
        indexes = {
            str(r.indexdef)
            for r in await conn.execute(
                text("SELECT indexdef FROM pg_indexes WHERE tablename = 'poll_votes'")
            )
        }
    assert any("(poll_id, user_id)" in i and "UNIQUE" in i for i in indexes)
    assert any("(poll_id, option_id)" in i for i in indexes)


# ---------------------------------------------------------------- grants
async def test_the_app_updates_a_poll_s_status_only(migrator_engine: AsyncEngine) -> None:
    sql = (
        "SELECT table_name, column_name, privilege_type FROM information_schema.column_privileges "
        "WHERE grantee = :r AND table_name IN ('polls', 'poll_options', 'poll_votes') "
        "AND privilege_type NOT IN ('SELECT', 'INSERT')"
    )
    async with migrator_engine.connect() as conn:
        app = {tuple(r) for r in await conn.execute(text(sql), {"r": "drop_app"})}
    assert app == {("polls", "status", "UPDATE")}


async def test_drop_readonly_never_reads_votes(readonly_engine: AsyncEngine) -> None:
    """Security review M1: no column of `poll_votes` (a vote's time, matched with the `idempotency_keys` row
    of the same transaction, would name the voter); the polls and their options are readable."""
    async with readonly_engine.connect() as conn:
        await conn.execute(text("SELECT * FROM polls, poll_options LIMIT 1"))
    for column in ("user_id", "created_at", "poll_id, option_id", "count(*)", "*"):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with readonly_engine.connect() as conn:
                await conn.execute(text(f"SELECT {column} FROM poll_votes"))


# ---------------------------------------------------------------- on the migration database
async def _as_admin(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params or {})
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql, params))


def test_downgrade_refuses_while_a_poll_exists_then_goes(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, POLLS)
    try:
        _admin(
            db_urls,
            "INSERT INTO polls (id, title, opens_at, ends_at, created_by) VALUES (:id, 'x', "
            "date_trunc('milliseconds', now()), date_trunc('milliseconds', now()) + interval '1 day', :by)",
            {"id": uuid.uuid4(), "by": uuid.uuid4()},
        )
        with pytest.raises(DBAPIError, match="undoing 0026 would lose them") as err:
            command.downgrade(cfg, BEFORE)
        assert sqlstate_of(err.value) == "23001"
        assert _admin(db_urls, "SELECT version_num FROM alembic_version") == [(POLLS,)]
        _admin(db_urls, "TRUNCATE polls CASCADE")
        command.downgrade(cfg, BEFORE)
        left = _admin(
            db_urls,
            "SELECT (SELECT count(*) FROM pg_class WHERE relname LIKE 'poll%'), "
            "(SELECT count(*) FROM pg_proc WHERE proname LIKE 'guard_poll%')",
        )
        assert left == [(0, 0)]
    finally:
        command.downgrade(cfg, "base")
