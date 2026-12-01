"""B25: migration 0023 (plan §5, D4, D10). At head on the test database, as the app role: the postpone kind
and its bound start on `admin_approvals`, the drop's first start set once, and the reminder fan-out keyed
per start. On the migration database: the upgrade refused while a drop runs, the backfill of the reminder
marks, the downgrade back to 0022 with 0005's guard and 0011's key restored, and the downgrade refused once a
postpone exists.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.shared.ids import uuid7
from tests._db import ADMIN_A, ADMIN_B, DbUrls, alembic_config
from tests._drops import insert_drop, insert_product, move_status, phases_json

pytestmark = pytest.mark.slow

BEFORE = "0022_delivery_photo"
POSTPONE = "0023_admin_postpone"
NOW_MS = "date_trunc('milliseconds', clock_timestamp())"
_GUARD = "SELECT pg_get_functiondef('public.guard_admin_approval_write()'::regprocedure)"


async def _sql(engine: AsyncEngine, statement: str, **params: Any) -> list[Any]:
    async with engine.begin() as conn:
        result = await conn.execute(text(statement), params)
        return list(result.all()) if result.returns_rows else []


async def _refused(engine: AsyncEngine, statement: str, match: str, **params: Any) -> None:
    with pytest.raises(DBAPIError) as caught:
        await _sql(engine, statement, **params)
    assert getattr(caught.value.orig, "sqlstate", None) == "23514", caught.value
    assert match in str(caught.value.orig)


async def _drop(engine: AsyncEngine, status: str = "SCHEDULED") -> tuple[uuid.UUID, datetime]:
    async with engine.begin() as conn:
        drop, start = await insert_drop(conn, await insert_product(conn))
        if status != "SCHEDULED":
            await move_status(conn, drop, status)
    return drop, start


_REQUEST = (
    "INSERT INTO admin_approvals (id, kind, drop_id, reason, requested_by, requested_at, expires_at, "
    f"start_at) VALUES (:id, :k, :d, 'the supplier moved it', :by, {NOW_MS}, "
    f"{NOW_MS} + interval '15 minutes', :s)"
)


# ---------------------------------------------------------------- at head, as the app role
async def test_a_postpone_request_carries_its_start_and_only_a_postpone(app_engine: AsyncEngine) -> None:
    drop, start = await _drop(app_engine)
    later = start + timedelta(days=1)
    for kind, at in (("DROP_POSTPONE", None), ("DROP_PAUSE", later), ("DROP_CANCEL", later)):
        await _refused(
            app_engine,
            _REQUEST,
            "admin_approvals_start_only_postpone",
            id=uuid7(),
            k=kind,
            d=drop,
            by=ADMIN_A,
            s=at,
        )
    await _refused(
        app_engine,
        _REQUEST,
        "admin_approvals_start_at_ms",
        id=uuid7(),
        k="DROP_POSTPONE",
        d=drop,
        by=ADMIN_A,
        s=later + timedelta(microseconds=1),
    )
    await _sql(app_engine, _REQUEST, id=uuid7(), k="DROP_POSTPONE", d=drop, by=ADMIN_A, s=later)
    await _sql(app_engine, _REQUEST, id=uuid7(), k="DROP_PAUSE", d=drop, by=ADMIN_A, s=None)


async def test_the_approver_applies_the_requested_start(app_engine: AsyncEngine) -> None:
    """0023's guard: `start_at` is one of the columns an update never changes."""
    drop, start = await _drop(app_engine)
    asked = uuid7()
    await _sql(
        app_engine, _REQUEST, id=asked, k="DROP_POSTPONE", d=drop, by=ADMIN_A, s=start + timedelta(days=1)
    )
    approve = (
        f"UPDATE admin_approvals SET status = 'APPROVED', approved_by = :by, approved_at = {NOW_MS}, "
        "approval_note = 'approved by the second admin', start_at = :s WHERE id = :id"
    )
    await _refused(
        app_engine, approve, "unchanged otherwise", id=asked, by=ADMIN_B, s=start + timedelta(days=2)
    )
    await _refused(
        app_engine,
        "UPDATE admin_approvals SET start_at = :s WHERE id = :id",
        "unchanged otherwise",
        id=asked,
        s=start + timedelta(days=2),
    )
    await _sql(
        app_engine, approve, id=asked, by=ADMIN_B, s=start + timedelta(days=1)
    )  # the same start: allowed
    (row,) = await _sql(app_engine, "SELECT status, start_at FROM admin_approvals WHERE id = :id", id=asked)
    assert tuple(row) == ("APPROVED", start + timedelta(days=1))


async def test_the_first_start_is_set_once_by_a_later_start(app_engine: AsyncEngine) -> None:
    drop, start = await _drop(app_engine)
    first = "UPDATE drops SET postponed_from_start_at = :f, start_at = :s WHERE id = :d"
    await _refused(app_engine, first, "set once", d=drop, f=start, s=start)  # the start didn't move
    await _refused(
        app_engine, first, "set once", d=drop, f=start - timedelta(hours=1), s=start + timedelta(days=1)
    )
    await _sql(
        app_engine, first, d=drop, f=start, s=start + timedelta(days=1)
    )  # NULL → the start then: allowed
    for value in (start - timedelta(hours=1), None):
        await _refused(
            app_engine,
            "UPDATE drops SET postponed_from_start_at = :f WHERE id = :d",
            "set once",
            d=drop,
            f=value,
        )
    await _sql(
        app_engine, "UPDATE drops SET start_at = :s WHERE id = :d", d=drop, s=start + timedelta(days=3)
    )
    await _refused(
        app_engine,
        "UPDATE drops SET start_at = :s WHERE id = :d",
        "drops_postponed_before_start",
        d=drop,
        s=start,
    )
    (row,) = await _sql(app_engine, "SELECT postponed_from_start_at FROM drops WHERE id = :d", d=drop)
    assert row[0] == start

    live, live_start = await _drop(app_engine, "LIVE")
    await _refused(app_engine, first, "set once", d=live, f=live_start, s=live_start + timedelta(days=1))


async def test_0023_functions_are_hardened(migrator_engine: AsyncEngine) -> None:
    """As every guard since 0001: owned by `drop_migrator`, a fixed `search_path`, not SECURITY DEFINER, no
    EXECUTE for the app roles (security review MINOR 3); the first start's triggers fire only when it is given
    or changed, so no bid statement runs them."""
    async with migrator_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT p.proname, p.proconfig, p.prosecdef, pg_get_userbyid(p.proowner), "
                    "has_function_privilege('drop_app', p.oid, 'EXECUTE'), "
                    "has_function_privilege('drop_readonly', p.oid, 'EXECUTE') "
                    "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'public' "
                    "AND p.proname IN ('fill_reminder_start', 'guard_admin_approval_write', "
                    "'guard_postponed_from') "
                    "ORDER BY p.proname"
                )
            )
        ).all()
        triggers = (
            await conn.execute(
                text(
                    "SELECT tgname, pg_get_triggerdef(oid) FROM pg_trigger WHERE tgrelid = 'drops'::regclass "
                    "AND tgname LIKE 'drops_postponed_from%' ORDER BY tgname"
                )
            )
        ).all()
    hardened = (["search_path=pg_catalog, pg_temp"], False, "drop_migrator", False, False)
    assert [tuple(r) for r in rows] == [
        ("fill_reminder_start", *hardened),
        ("guard_admin_approval_write", *hardened),
        ("guard_postponed_from", *hardened),
    ]
    (guard, insert) = [
        str(d) for _, d in sorted(triggers, key=lambda t: t[0] != "drops_postponed_from_guard")
    ]
    assert "BEFORE UPDATE OF postponed_from_start_at ON public.drops" in guard
    assert "(new.postponed_from_start_at IS DISTINCT FROM old.postponed_from_start_at)" in guard
    assert "BEFORE INSERT ON public.drops" in insert and "(new.postponed_from_start_at IS NOT NULL)" in insert


async def test_a_new_drop_has_no_first_start(app_engine: AsyncEngine) -> None:
    drop, start = await _drop(app_engine)
    await _refused(
        app_engine,
        "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, "
        "phases, max_duration_s, min_registrations, entry_fee_santim, code, postponed_from_start_at) "
        "SELECT :id, product_id, 'DRAFT', registration_opens_at, start_at, fee_ladder_santim, phases, "
        "max_duration_s, min_registrations, entry_fee_santim, drop_code(), start_at - interval '1 hour' "
        "FROM drops WHERE id = :d",
        "set once",
        id=uuid7(),
        d=drop,
    )
    assert start is not None


async def test_a_reminder_fan_out_is_once_per_start(app_engine: AsyncEngine) -> None:
    drop, start = await _drop(app_engine)
    mark = "INSERT INTO notice_fanouts (drop_id, kind, start_at) VALUES (:d, :k, :s) ON CONFLICT DO NOTHING"
    await _refused(
        app_engine,
        mark.replace(" ON CONFLICT DO NOTHING", ""),
        "notice_fanouts_start_only_reminders",
        d=drop,
        k="RESULT",
        s=start,
    )
    for kind, at in (
        ("REMINDER_15M", start),
        ("REMINDER_15M", start),
        ("REMINDER_15M", start + timedelta(days=1)),
        ("RESULT", None),
        ("RESULT", None),
    ):
        await _sql(app_engine, mark, d=drop, k=kind, s=at)
    old_worker = "INSERT INTO notice_fanouts (drop_id, kind) VALUES (:d, :k) ON CONFLICT DO NOTHING"
    other, other_start = await _drop(app_engine)
    await _sql(app_engine, old_worker, d=other, k="REMINDER_15M")  # a worker from before 0023: no start
    (filled,) = await _sql(app_engine, "SELECT start_at FROM notice_fanouts WHERE drop_id = :d", d=other)
    assert filled[0] == other_start  # the drop's start then, as the backfill (concurrency review MINOR 1)
    await _sql(app_engine, old_worker, d=other, k="REMINDER_15M")  # and once per start, as the new worker's
    assert len(await _sql(app_engine, "SELECT 1 FROM notice_fanouts WHERE drop_id = :d", d=other)) == 1
    rows = await _sql(
        app_engine, "SELECT kind, start_at FROM notice_fanouts WHERE drop_id = :d ORDER BY 1, 2", d=drop
    )
    assert [tuple(r) for r in rows] == [
        ("REMINDER_15M", start),
        ("REMINDER_15M", start + timedelta(days=1)),
        ("RESULT", None),  # NULLS NOT DISTINCT: once per drop, as before
    ]


# ---------------------------------------------------------------- on the migration database
async def _as_admin(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            # rows stand alone (no product, user or approval flow): FKs and triggers are off under `replica`
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params or {})
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql, params))


def _seed_drop(urls: DbUrls, status: str, start: datetime) -> uuid.UUID:
    drop = uuid7()
    _admin(
        urls,
        "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, "
        "phases, max_duration_s, min_registrations, entry_fee_santim, code) "
        "VALUES (:id, :p, :s, :opens, :start, :ladder, CAST(:phases AS jsonb), 10800, 2, 1000, drop_code())",
        {
            "id": drop,
            "p": uuid.uuid4(),
            "s": status,
            "opens": start - timedelta(days=1),
            "start": start,
            "ladder": list(DEFAULT_LADDER_SANTIM),
            "phases": phases_json(),
        },
    )
    return drop


def test_upgrade_backfills_the_reminder_marks_and_downgrade_restores_0022(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        guard_0005 = _admin(db_urls, _GUARD)
        far = datetime.now(UTC).replace(microsecond=0) + timedelta(
            days=30
        )  # far from its start: between drops
        drop = _seed_drop(db_urls, "SCHEDULED", far)
        _admin(
            db_urls,
            "INSERT INTO notice_fanouts (drop_id, kind) VALUES (:d, 'REMINDER_15M'), (:d, 'RESULT')",
            {"d": drop},
        )
        live = _seed_drop(db_urls, "LIVE", far)
        with pytest.raises(DBAPIError) as caught:  # never while a drop runs
            command.upgrade(cfg, POSTPONE)
        assert getattr(caught.value.orig, "sqlstate", None) == "55006", caught.value
        _admin(db_urls, "UPDATE drops SET status = 'CANCELLED' WHERE id = :d", {"d": live})

        command.upgrade(cfg, POSTPONE)
        marks = _admin(
            db_urls, "SELECT kind, start_at FROM notice_fanouts WHERE drop_id = :d ORDER BY kind", {"d": drop}
        )
        assert marks == [("REMINDER_15M", far), ("RESULT", None)]  # the start each reminder was for
        assert _admin(db_urls, "SELECT postponed_from_start_at FROM drops WHERE id = :d", {"d": drop}) == [
            (None,)
        ]
        assert "start_at IS DISTINCT FROM" in _admin(db_urls, _GUARD)[0][0]

        command.downgrade(cfg, BEFORE)
        assert _admin(db_urls, _GUARD) == guard_0005  # 0005's guard back, word for word
        keys = _admin(
            db_urls,
            "SELECT conname FROM pg_constraint WHERE conrelid = 'notice_fanouts'::regclass "
            "AND contype IN ('p', 'u')",
        )
        assert keys == [("notice_fanouts_pkey",)]
        columns = {
            (t, c)
            for t, c in _admin(
                db_urls,
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "AND table_name IN ('drops', 'admin_approvals', 'notice_fanouts')",
            )
        }
        assert (
            not {
                ("drops", "postponed_from_start_at"),
                ("admin_approvals", "start_at"),
                ("notice_fanouts", "start_at"),
            }
            & columns
        )

        command.upgrade(cfg, POSTPONE)  # up again, then a postpone exists: 0023 can't be undone
        _admin(
            db_urls,
            "INSERT INTO admin_approvals (id, kind, drop_id, reason, requested_by, requested_at, expires_at, "
            f"start_at) VALUES (:id, 'DROP_POSTPONE', :d, 'the supplier moved it', :by, {NOW_MS}, "
            f"{NOW_MS} + interval '15 minutes', :s)",
            {"id": uuid7(), "d": drop, "by": ADMIN_A, "s": far + timedelta(days=1)},
        )
        with pytest.raises(DBAPIError) as refused:
            command.downgrade(cfg, BEFORE)
        assert getattr(refused.value.orig, "sqlstate", None) == "55006", refused.value
    finally:
        _admin(db_urls, "DELETE FROM admin_approvals")
        _admin(db_urls, "DELETE FROM notice_fanouts")
        _admin(db_urls, "DELETE FROM drops")
        command.downgrade(cfg, "base")
