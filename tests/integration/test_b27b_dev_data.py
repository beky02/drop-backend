"""B27b: dev data on demand. `make dev`'s migrate step on the migration database (empty, older, a revision
this checkout doesn't know, a non-dev row), and `make seed-drop` on the test database (criteria 1–3).

Times are compared with the database time the tool read (`SeedDropSummary.now`), never an elapsed bound
(B13a).
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.clock import DEFAULT_PHASES, from_ms, new_deadline, start_deadline, to_ms
from app.core.schedule import join_open
from app.modules.invariants.interface import check_all
from app.modules.lifecycle.interface import start_drop
from app.modules.wallet.interface import get_balance
from app.shared.db import snapshot, tx
from app.shared.errors import ProblemError
from tests._api import ApiRig
from tests._db import DbUrls, alembic_config
from tools.dev_migrate import MigrateRefusedError, known_revisions, migrate
from tools.dev_migrate import alembic_config as checkout_config
from tools.seed_drop import ACTION, SeedDropSummary, seed_drop

pytestmark = pytest.mark.slow

OLDER = "0014_phone_login"
UNKNOWN = "0099_from_a_worktree"


async def _as_admin(url: str, sql: str) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql))
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql))


def _version(urls: DbUrls) -> list[str]:
    return [row[0] for row in _admin(urls, "SELECT version_num FROM alembic_version")]


def _head() -> str:
    _, heads = known_revisions(checkout_config())
    (head,) = heads
    return head


# --- make dev's migrate step (D1), on the migration database ------------------------------------------------


def test_migrate_on_an_empty_database(db_urls: DbUrls) -> None:
    """The order drop-frontend needed by hand (compose up, make migrate, make dev) is one step now."""
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.downgrade(cfg, "base")
    try:
        line = migrate(db_urls.mig_db_migrator, env="test")
        assert line == f"database at empty → head {_head()}"
        assert _version(db_urls) == [_head()]
        assert _admin(db_urls, "SELECT env FROM deployment") == [("test",)]
        assert migrate(db_urls.mig_db_migrator, env="test") == f"database already at head {_head()}"
    finally:
        command.downgrade(cfg, "base")


def test_migrate_brings_an_older_database_to_head(db_urls: DbUrls) -> None:
    """28 Nov 2026: the dev database stayed at 0014 and `GET /v1/drops` answered 500 until `make migrate`."""
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, OLDER)
    try:
        assert migrate(db_urls.mig_db_migrator, env="dev") == f"database at {OLDER} → head {_head()}"
        assert _version(db_urls) == [_head()]
    finally:
        command.downgrade(cfg, "base")


def test_migrate_refuses_unknown_revision(db_urls: DbUrls) -> None:
    """Another worktree's migration on the shared dev database: stop with its name, change nothing."""
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, OLDER)
    try:
        _admin(db_urls, f"UPDATE alembic_version SET version_num = '{UNKNOWN}'")
        with pytest.raises(MigrateRefusedError, match=UNKNOWN) as err:
            migrate(db_urls.mig_db_migrator, env="dev")
        assert "make dev stops here" in str(err.value)
        assert _version(db_urls) == [UNKNOWN]
        assert "postgresql" not in str(err.value)  # rule 11: no URL
    finally:
        _admin(db_urls, f"UPDATE alembic_version SET version_num = '{OLDER}'")
        command.downgrade(cfg, "base")


@pytest.mark.parametrize("recorded", ["staging", "production"])
def test_migrate_refuses_a_database_recorded_outside_dev_test(db_urls: DbUrls, recorded: str) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, OLDER)
    try:
        _admin(db_urls, f"UPDATE deployment SET env = '{recorded}'")
        with pytest.raises(MigrateRefusedError, match=f"env='{recorded}'"):
            migrate(db_urls.mig_db_migrator, env="dev")
        assert _version(db_urls) == [OLDER]
    finally:
        _admin(db_urls, "UPDATE deployment SET env = 'test'")
        command.downgrade(cfg, "base")


# --- make seed-drop, on the test database ------------------------------------------------------------------


async def _count(engine: AsyncEngine, table: str) -> int:
    async with snapshot(engine) as conn:
        return int((await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())


def _expected_live_deadline(summary: SeedDropSummary) -> int:
    started = to_ms(summary.now - timedelta(seconds=60))
    deadline = start_deadline(started, DEFAULT_PHASES)
    for gap in (20, 40):
        _, deadline = new_deadline(started, 0, deadline, started + gap * 1000, DEFAULT_PHASES)
    return deadline


async def test_seed_drop_on_an_empty_database(
    api: ApiRig, readonly_engine: AsyncEngine, paid_flags_on: DbUrls
) -> None:
    """ADR-009: `paid_flags_on` stands for the tool's own switch (`_main`, as the migrator)."""
    summary = await seed_drop(api.engine, env="test")
    assert summary.seeded  # a fresh database needs only this command
    sched, live = summary.scheduled, summary.live

    assert (sched.status, sched.start_at, sched.deadline_at) == (
        "SCHEDULED",
        summary.now + timedelta(minutes=5),
        None,
    )
    assert live.status == "LIVE" and live.start_at == summary.now - timedelta(seconds=60)
    assert live.deadline_at == from_ms(_expected_live_deadline(summary))
    assert live.deadline_at - summary.now == timedelta(seconds=280)  # D3: at least 4 min ahead
    async with snapshot(readonly_engine) as conn:  # B21f: the floor at the last seed bid, as a bid leaves it
        floor = await conn.execute(text("SELECT time_floor_at FROM drops WHERE id = :d"), {"d": live.id})
        assert floor.scalar_one() == summary.now - timedelta(seconds=20)

    upcoming = (await api.client.get("/v1/drops", params={"status": "upcoming"})).json()["items"]
    lives = (await api.client.get("/v1/drops", params={"status": "live"})).json()["items"]
    assert str(sched.id) in [d["id"] for d in upcoming]
    assert str(live.id) in [d["id"] for d in lives]
    by_code = (await api.client.get(f"/v1/drops/by-code/{sched.code}")).json()
    assert by_code["id"] == str(sched.id)

    async with snapshot(readonly_engine) as conn:
        rows = await conn.execute(
            text("SELECT id, status, registration_opens_at, deadline_at FROM drops WHERE id = ANY(:ids)"),
            {"ids": [sched.id, live.id]},
        )
        for row in rows:
            opens, deadline = to_ms(row.registration_opens_at), row.deadline_at
            assert join_open(row.status, opens, to_ms(deadline) if deadline else None, to_ms(summary.now))
        bids = (
            await conn.execute(text("SELECT count(*) FROM bids WHERE drop_id = :d"), {"d": live.id})
        ).scalar_one()
        regs = (
            await conn.execute(text("SELECT count(*) FROM registrations WHERE drop_id = :d"), {"d": sched.id})
        ).scalar_one()
    assert (bids, regs) == (2, 2)

    async with tx(api.engine) as conn:  # B25a: no funding gate; the engine starts it at its start
        outcome = await start_drop(conn, sched.id)
    assert (outcome.result, outcome.next_due) == ("NOT_DUE", sched.start_at)

    async with snapshot(readonly_engine) as conn:
        assert await check_all(conn) == []


async def test_seed_drop_twice_adds_two_more(
    app_engine: AsyncEngine, readonly_engine: AsyncEngine, paid_flags_on: DbUrls
) -> None:
    first = await seed_drop(app_engine, env="test", minutes=1)
    assert first.scheduled.start_at == first.now + timedelta(minutes=1)
    assert await _count(readonly_engine, "drops") == 3 + 2
    second = await seed_drop(app_engine, env="test")
    assert not second.seeded
    assert await _count(readonly_engine, "drops") == 3 + 4
    assert len({first.scheduled.id, first.live.id, second.scheduled.id, second.live.id}) == 4

    async with snapshot(readonly_engine) as conn:
        pairs = await conn.execute(
            text(
                "SELECT r.drop_id, array_agg(u.handle ORDER BY u.handle) AS handles FROM registrations r "
                "JOIN users u ON u.id = r.user_id WHERE r.drop_id = ANY(:ids) GROUP BY r.drop_id"
            ),
            {"ids": [first.scheduled.id, second.scheduled.id]},
        )
        handles = {row.drop_id: list(row.handles) for row in pairs}
        user1 = (await conn.execute(text("SELECT id FROM users WHERE handle = 'Seed_01'"))).scalar_one()
        after_first = await get_balance(conn, user1)
    assert handles == {
        first.scheduled.id: ["Seed_01", "Seed_02"],
        second.scheduled.id: ["Seed_03", "Seed_04"],
    }

    await seed_drop(app_engine, env="test")  # users 5–6
    await seed_drop(app_engine, env="test")  # users 1–2 again: topped up by what the call spends
    async with snapshot(readonly_engine) as conn:
        assert await get_balance(conn, user1) == after_first
        calls = (
            await conn.execute(text("SELECT count(*) FROM audit_log WHERE action = :a"), {"a": ACTION})
        ).scalar_one()
        assert calls == 4
        assert await check_all(conn) == []


@pytest.mark.parametrize("env", ["staging", "production"])
async def test_seed_drop_refuses_outside_dev_test(
    app_engine: AsyncEngine, readonly_engine: AsyncEngine, env: str
) -> None:
    with pytest.raises(RuntimeError, match="refuses"):
        await seed_drop(app_engine, env=env)
    assert (await _count(readonly_engine, "users"), await _count(readonly_engine, "drops")) == (0, 0)


@pytest.mark.parametrize("recorded", ["staging", "production"])
async def test_seed_drop_refuses_a_database_recorded_outside_dev_test(
    app_engine: AsyncEngine, readonly_engine: AsyncEngine, clean_db: DbUrls, recorded: str
) -> None:
    await _as_admin(clean_db.admin, f"UPDATE deployment SET env = '{recorded}'")  # clean_db resets it after
    with pytest.raises(RuntimeError, match=f"env='{recorded}'"):
        await seed_drop(app_engine, env="test")
    assert (await _count(readonly_engine, "users"), await _count(readonly_engine, "drops")) == (0, 0)


async def test_seed_drop_stopped_by_a_limit_writes_nothing(
    app_engine: AsyncEngine, readonly_engine: AsyncEngine, paid_flags_on: DbUrls
) -> None:
    """Ledger-money review: a spend refused by a seed user's daily limit rolls the whole call back."""
    await seed_drop(app_engine, env="test")  # users 1–2; the next call uses users 3–4
    async with tx(app_engine) as conn:
        await conn.execute(
            text(
                "UPDATE user_limits SET daily_limit_santim = 500 "
                "WHERE user_id = (SELECT id FROM users WHERE handle = 'Seed_03')"
            )
        )
    before = [await _count(readonly_engine, t) for t in ("drops", "ledger_entries", "registrations", "bids")]
    with pytest.raises(ProblemError) as err:
        await seed_drop(app_engine, env="test")
    assert err.value.code == "LIMIT_REACHED_DAILY"
    after = [await _count(readonly_engine, t) for t in ("drops", "ledger_entries", "registrations", "bids")]
    assert after == before
    async with snapshot(readonly_engine) as conn:
        calls = (
            await conn.execute(text("SELECT count(*) FROM audit_log WHERE action = :a"), {"a": ACTION})
        ).scalar_one()
        assert calls == 1  # the rotation did not advance
        assert await check_all(conn) == []
