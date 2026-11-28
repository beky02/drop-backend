"""B22a: migration 0019 (plan §5 criteria 1, 2, 13). At head on the test database, as the app role: the
inbox's guard (`inbox_notifications_guard`): a read mark once, an OUTBID moving forward only, nothing else
changing, the database clock for its times, a DELETE only 90 days on; the params' keys; the progress rows'
guard. On the migration database: up, down, up.

Old rows are made by the superuser with the triggers off (`superuser_sql`), never by waiting (B13a).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.shared.db import tx
from app.shared.ids import uuid7
from tests._claims import superuser_sql
from tests._db import DbUrls, alembic_config

pytestmark = pytest.mark.slow

BEFORE = "0018_entry_fee_ack"
INBOX = "0019_notifications_inbox"
CHECK_VIOLATION = "23514"
NOW = "date_trunc('milliseconds', clock_timestamp())"

_INSERT = (
    "INSERT INTO inbox_notifications (id, user_id, drop_id, type, ref_id, params, seq) "
    "VALUES (:id, :u, :d, :t, :d, CAST(:p AS jsonb), :s)"
)


async def _notice(
    engine: AsyncEngine,
    kind: str = "WINNER_ANNOUNCED",
    params: dict[str, Any] | None = None,
    seq: int | None = None,
) -> uuid.UUID:
    row = uuid7()
    async with tx(engine) as conn:
        await conn.execute(
            text(_INSERT),
            {"id": row, "u": uuid7(), "d": uuid7(), "t": kind, "p": json.dumps(params or {}), "s": seq},
        )
    return row


async def _row(engine: AsyncEngine, row: uuid.UUID) -> Any:
    async with engine.connect() as conn:
        return (
            await conn.execute(text("SELECT * FROM inbox_notifications WHERE id = :id"), {"id": row})
        ).one()


async def _refused(engine: AsyncEngine, sql: str, params: dict[str, Any], message: str) -> None:
    with pytest.raises(DBAPIError) as caught:
        async with tx(engine) as conn:
            await conn.execute(text(sql), params)
    assert getattr(caught.value.orig, "sqlstate", None) == CHECK_VIOLATION
    assert message in str(caught.value)


# ---------------------------------------------------------------- at head, as the app role
async def test_a_new_row_is_unread_at_the_database_clock(app_engine: AsyncEngine) -> None:
    row = await _row(app_engine, await _notice(app_engine))
    async with app_engine.connect() as conn:
        now = (await conn.execute(text(f"SELECT {NOW}"))).scalar_one()
    assert row.read_at is None and row.created_at <= now


async def test_a_read_mark_is_set_once(app_engine: AsyncEngine) -> None:
    row = await _notice(app_engine)
    async with tx(app_engine) as conn:
        await conn.execute(
            text(f"UPDATE inbox_notifications SET read_at = {NOW} WHERE id = :id"), {"id": row}
        )
    marked = (await _row(app_engine, row)).read_at
    assert marked is not None
    unchanged = "an inbox notification changes only by a read mark or an outbid moving forward"
    await _refused(
        app_engine, "UPDATE inbox_notifications SET read_at = NULL WHERE id = :id", {"id": row}, unchanged
    )
    await _refused(
        app_engine,
        "UPDATE inbox_notifications SET read_at = read_at + interval '1 day' WHERE id = :id",
        {"id": row},
        unchanged,
    )
    async with tx(app_engine) as conn:  # an update that changes nothing passes
        await conn.execute(
            text("UPDATE inbox_notifications SET read_at = read_at WHERE id = :id"), {"id": row}
        )
    assert (await _row(app_engine, row)).read_at == marked


@pytest.mark.parametrize(
    "assignment",
    [
        "user_id = gen_random_uuid()",
        "drop_id = gen_random_uuid()",
        "ref_id = gen_random_uuid()",
        "type = 'PRIZE_WAITING'",
    ],
)
async def test_a_row_never_changes_its_owner_or_type(app_engine: AsyncEngine, assignment: str) -> None:
    row = await _notice(app_engine)
    await _refused(
        app_engine,
        f"UPDATE inbox_notifications SET {assignment} WHERE id = :id",
        {"id": row},
        "an inbox notification never changes its owner, drop or type",
    )


async def test_only_a_read_mark_changes_a_row_that_is_not_an_outbid(app_engine: AsyncEngine) -> None:
    row = await _notice(app_engine, params={"handle": "Abebe_1"})
    await _refused(
        app_engine,
        'UPDATE inbox_notifications SET params = \'{"handle": "Other_2"}\' WHERE id = :id',
        {"id": row},
        "changes only by a read mark or an outbid moving forward",
    )


async def test_an_outbid_moves_forward_only(app_engine: AsyncEngine) -> None:
    row = await _notice(app_engine, "OUTBID", {"handle": "Abebe_1", "nextFeeSantim": 300}, seq=2)
    async with tx(app_engine) as conn:
        await conn.execute(
            text(f"UPDATE inbox_notifications SET read_at = {NOW} WHERE id = :id"), {"id": row}
        )
    before = await _row(app_engine, row)
    forward = (
        'UPDATE inbox_notifications SET seq = :s, params = \'{"handle": "Kebede_2"}\', '
        f"created_at = {NOW}, read_at = NULL WHERE id = :id"
    )
    async with tx(app_engine) as conn:
        await conn.execute(text(forward), {"s": 3, "id": row})
    after = await _row(app_engine, row)
    assert (after.seq, after.read_at, after.params) == (3, None, {"handle": "Kebede_2"})
    assert after.created_at >= before.created_at
    message = "changes only by a read mark or an outbid moving forward"
    for seq in (3, 1):  # the same seq or an older one
        await _refused(app_engine, forward, {"s": seq, "id": row}, message)
    await _refused(  # forward, but still read or at an old time
        app_engine,
        "UPDATE inbox_notifications SET seq = 9, created_at = created_at - interval '1 day' WHERE id = :id",
        {"id": row},
        message,
    )


async def test_times_are_the_database_clock(app_engine: AsyncEngine) -> None:
    starts = "an inbox notification starts unread, at the database clock"
    old = (
        "INSERT INTO inbox_notifications (id, user_id, drop_id, type, ref_id, created_at) VALUES "
        "(:id, :id, :id, 'PRIZE_WAITING', :id, "
        "date_trunc('milliseconds', clock_timestamp() - interval '1 day'))"
    )
    await _refused(app_engine, old, {"id": uuid7()}, starts)
    read = (
        "INSERT INTO inbox_notifications (id, user_id, drop_id, type, ref_id, read_at) VALUES "
        f"(:id, :id, :id, 'PRIZE_WAITING', :id, {NOW})"
    )
    await _refused(app_engine, read, {"id": uuid7()}, starts)
    row = await _notice(app_engine)
    await _refused(
        app_engine,
        "UPDATE inbox_notifications SET read_at = created_at + interval '1 day' WHERE id = :id",
        {"id": row},
        "changes only by a read mark",
    )


async def test_a_row_is_deleted_only_after_90_days(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    fresh, old = await _notice(app_engine), await _notice(app_engine)
    await _refused(
        app_engine,
        "DELETE FROM inbox_notifications WHERE id = :id",
        {"id": fresh},
        "an inbox notification is deleted only 90 days after it was written",
    )
    await superuser_sql(
        clean_db.admin,
        "UPDATE inbox_notifications SET created_at = created_at - interval '2160 hours' WHERE id = :id",
        {"id": old},
    )
    async with tx(app_engine) as conn:
        deleted = await conn.execute(text("DELETE FROM inbox_notifications WHERE id = :id"), {"id": old})
    assert deleted.rowcount == 1


@pytest.mark.parametrize(
    "params",
    [
        {"phone": "+251911000000"},
        {"phoneMask": "+251 9•• ••• •00"},
        {"handle": "Abebe_1", "msisdn": "+251911000000"},
    ],
)
async def test_params_hold_only_the_contract_keys(app_engine: AsyncEngine, params: dict[str, Any]) -> None:
    await _refused(
        app_engine,
        _INSERT,
        {"id": uuid7(), "u": uuid7(), "d": uuid7(), "t": "PRIZE_WAITING", "p": json.dumps(params), "s": None},
        "inbox_notifications_param_keys",
    )


@pytest.mark.parametrize(
    "params",
    [
        {"handle": 5},
        {"handle": {"msisdn": "+251911000000"}},  # a nested value can't smuggle a number in
        {"amountSantim": "1200"},
        {"amountSantim": None},
        {"nextFeeSantim": "300"},
        {"startAt": 1764000000000},
        {"status": True},
    ],
)
async def test_params_have_the_contract_types(app_engine: AsyncEngine, params: dict[str, Any]) -> None:
    """Security-privacy NIT 8: each key of its JSON type (a null next fee is allowed: OUTBID's last bid)."""
    await _refused(
        app_engine,
        _INSERT,
        {"id": uuid7(), "u": uuid7(), "d": uuid7(), "t": "PRIZE_WAITING", "p": json.dumps(params), "s": None},
        "inbox_notifications_param_types",
    )


@pytest.mark.parametrize(
    ("kind", "seq", "drop", "constraint"),
    [
        ("OUTBID", None, True, "inbox_notifications_seq_iff_outbid"),
        ("PRIZE_WAITING", 3, True, "inbox_notifications_seq_iff_outbid"),
        ("PRIZE_WAITING", None, False, "inbox_notifications_drop_unless_credit"),
        ("DEMO_CREDIT", None, True, "inbox_notifications_drop_unless_credit"),
        ("JOINED", None, True, "inbox_notifications_type_check"),
    ],
)
async def test_the_row_checks(
    app_engine: AsyncEngine, kind: str, seq: int | None, drop: bool, constraint: str
) -> None:
    sql = (
        "INSERT INTO inbox_notifications (id, user_id, drop_id, type, ref_id, seq) "
        "VALUES (:id, :id, :d, :t, :id, :s)"
    )
    row = uuid7()
    await _refused(app_engine, sql, {"id": row, "d": row if drop else None, "t": kind, "s": seq}, constraint)


async def test_progress_moves_forward_and_is_deleted_after_90_days(
    app_engine: AsyncEngine, clean_db: DbUrls
) -> None:
    drop = uuid7()
    params = {"d": drop}
    await _refused(  # concurrency-clock NIT-6: it starts at 0
        app_engine,
        "INSERT INTO inbox_outbid_progress (drop_id, seq) VALUES (:d, 5)",
        params,
        "outbid progress starts at 0",
    )
    async with tx(app_engine) as conn:
        await conn.execute(text("INSERT INTO inbox_outbid_progress (drop_id, seq) VALUES (:d, 0)"), params)
        await conn.execute(
            text(
                "UPDATE inbox_outbid_progress SET seq = 5, updated_at = clock_timestamp() WHERE drop_id = :d"
            ),
            params,
        )
    await _refused(
        app_engine,
        "UPDATE inbox_outbid_progress SET seq = 4, updated_at = clock_timestamp() WHERE drop_id = :d",
        params,
        "outbid progress only moves forward",
    )
    await _refused(  # and at the database clock: an old `updated_at` would make it deletable early
        app_engine,
        "UPDATE inbox_outbid_progress SET seq = 6, updated_at = updated_at - interval '1 day' "
        "WHERE drop_id = :d",
        params,
        "outbid progress moves at the database clock",
    )
    await _refused(
        app_engine,
        "DELETE FROM inbox_outbid_progress WHERE drop_id = :d",
        params,
        "outbid progress is deleted only 90 days after it last moved",
    )
    await superuser_sql(
        clean_db.admin,
        "UPDATE inbox_outbid_progress SET updated_at = updated_at - interval '2160 hours' WHERE drop_id = :d",
        params,
    )
    async with tx(app_engine) as conn:
        assert (
            await conn.execute(text("DELETE FROM inbox_outbid_progress WHERE drop_id = :d"), params)
        ).rowcount == 1


@pytest.mark.parametrize("name", ["guard_inbox_notification", "guard_inbox_outbid_progress"])
async def test_the_guards_are_hardened(migrator_engine: AsyncEngine, name: str) -> None:
    """As every guard since 0001: the migrator's, a fixed search_path, not SECURITY DEFINER, and no role of
    the app may EXECUTE it."""
    async with migrator_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT p.proconfig, p.prosecdef, pg_get_userbyid(p.proowner), "
                    "has_function_privilege('drop_app', p.oid, 'EXECUTE'), "
                    "has_function_privilege('drop_readonly', p.oid, 'EXECUTE') "
                    "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'public' AND p.proname = :name"
                ),
                {"name": name},
            )
        ).one()
    assert tuple(row) == (["search_path=pg_catalog, pg_temp"], False, "drop_migrator", False, False)


# ---------------------------------------------------------------- on the migration database
async def _as_admin(url: str, sql: str) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql))
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql))


_TABLES = (
    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' "
    "AND table_name IN ('inbox_notifications', 'inbox_outbid_progress') ORDER BY table_name"
)
_FUNCTIONS = (
    "SELECT proname FROM pg_proc "
    "WHERE proname IN ('guard_inbox_notification', 'guard_inbox_outbid_progress') ORDER BY proname"
)
_TRIGGERS = (
    "SELECT tgname FROM pg_trigger "
    "WHERE tgname IN ('inbox_notifications_guard', 'inbox_outbid_progress_guard') ORDER BY tgname"
)


def test_upgrade_creates_the_inbox_and_downgrade_removes_it(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        assert _admin(db_urls, _TABLES) == []
        command.upgrade(cfg, INBOX)
        assert _admin(db_urls, _TABLES) == [("inbox_notifications",), ("inbox_outbid_progress",)]
        assert _admin(db_urls, _FUNCTIONS) == [
            ("guard_inbox_notification",),
            ("guard_inbox_outbid_progress",),
        ]
        assert _admin(db_urls, _TRIGGERS) == [
            ("inbox_notifications_guard",),
            ("inbox_outbid_progress_guard",),
        ]
        command.downgrade(cfg, BEFORE)
        assert _admin(db_urls, _TABLES) == _admin(db_urls, _FUNCTIONS) == _admin(db_urls, _TRIGGERS) == []
        command.upgrade(cfg, "head")
        assert len(_admin(db_urls, _TABLES)) == 2
    finally:
        command.downgrade(cfg, "base")
