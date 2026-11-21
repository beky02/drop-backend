"""modules/limits.charge_counters (spec scope: upsert day+month rows FOR UPDATE, apply core.limits)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.money import Santim
from app.modules.limits.interface import charge_counters, effective_limits
from app.shared.db import tx
from app.shared.errors import ProblemError
from tests._db import insert_user

pytestmark = pytest.mark.slow

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)  # 15:00 in Addis


async def _user(engine: AsyncEngine, daily: int | None = None, monthly: int | None = None) -> uuid.UUID:
    async with tx(engine) as conn:
        u = uuid.UUID(await insert_user(conn))
        if daily is not None or monthly is not None:
            await conn.execute(
                text(
                    "INSERT INTO user_limits (user_id, daily_limit_santim, monthly_limit_santim) "
                    "VALUES (:u,:d,:m)"
                ),
                {"u": u, "d": daily or 30_000, "m": monthly or 200_000},
            )
    return u


async def _counters(engine: AsyncEngine, u: uuid.UUID) -> dict[str, int]:
    async with tx(engine) as conn:
        rows = await conn.execute(
            text("SELECT period, spent_santim FROM spend_counters WHERE user_id=:u"), {"u": u}
        )
        return {str(p): int(s) for p, s in rows}


async def test_creates_day_and_month_rows(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    async with tx(app_engine) as conn:
        snap = await charge_counters(conn, u, Santim(1000), NOW)
    assert await _counters(app_engine, u) == {"D:2026-11-18": 1000, "M:2026-11": 1000}
    assert (snap.today_spent_santim, snap.daily_limit_santim, snap.month_spent_santim) == (1000, 30_000, 1000)
    async with tx(app_engine) as conn:
        snap = await charge_counters(conn, u, Santim(500), NOW)
    assert snap.today_spent_santim == 1500 and snap.month_spent_santim == 1500


async def test_reaching_the_limit_is_ok_passing_it_is_not(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine, daily=1000)
    async with tx(app_engine) as conn:
        await charge_counters(conn, u, Santim(1000), NOW)
    with pytest.raises(ProblemError) as info:
        async with tx(app_engine) as conn:
            await charge_counters(conn, u, Santim(1), NOW)
    assert info.value.code == "LIMIT_REACHED_DAILY" and info.value.status == 409
    assert await _counters(app_engine, u) == {"D:2026-11-18": 1000, "M:2026-11": 1000}


async def test_monthly_after_daily(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine, daily=5000, monthly=6000)
    async with tx(app_engine) as conn:
        await charge_counters(conn, u, Santim(5000), NOW - timedelta(days=1))
    with pytest.raises(ProblemError) as info:
        async with tx(app_engine) as conn:
            await charge_counters(conn, u, Santim(1001), NOW)
    assert info.value.code == "LIMIT_REACHED_MONTHLY"
    with pytest.raises(ProblemError) as info:  # both broken → daily first
        async with tx(app_engine) as conn:
            await charge_counters(conn, u, Santim(5001), NOW)
    assert info.value.code == "LIMIT_REACHED_DAILY"


async def test_rejection_on_fresh_user_leaves_no_rows(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine, daily=100)
    with pytest.raises(ProblemError):
        async with tx(app_engine) as conn:
            await charge_counters(conn, u, Santim(101), NOW)
    assert await _counters(app_engine, u) == {}


async def test_addis_day_boundary(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine)
    before_midnight = datetime(2026, 11, 18, 20, 59, tzinfo=UTC)  # 23:59 EAT
    after_midnight = datetime(2026, 11, 18, 21, 1, tzinfo=UTC)  # 00:01 EAT on the 19th
    async with tx(app_engine) as conn:
        await charge_counters(conn, u, Santim(100), before_midnight)
        await charge_counters(conn, u, Santim(200), after_midnight)
    assert await _counters(app_engine, u) == {"D:2026-11-18": 100, "D:2026-11-19": 200, "M:2026-11": 300}


async def test_pending_raise_applies_only_after_effective_at(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine, daily=1000)
    async with tx(app_engine) as conn:
        await conn.execute(
            text(
                "UPDATE user_limits SET pending_daily_limit_santim = 5000, pending_effective_at = :t "
                "WHERE user_id=:u"
            ),
            {"t": NOW + timedelta(hours=24), "u": u},
        )
        assert (await effective_limits(conn, u, NOW)).daily_limit_santim == 1000
        assert (await effective_limits(conn, u, NOW + timedelta(hours=24))).daily_limit_santim == 5000
        assert (await effective_limits(conn, u, NOW + timedelta(hours=24))).monthly_limit_santim == 200_000


@pytest.mark.parametrize("bad", [0, -1])
async def test_amount_must_be_positive(app_engine: AsyncEngine, bad: int) -> None:
    async with tx(app_engine) as conn:
        with pytest.raises(ValueError):
            await charge_counters(conn, uuid.uuid4(), Santim(bad), NOW)


async def test_naive_now_rejected(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        with pytest.raises(ValueError, match="aware"):
            await charge_counters(conn, uuid.uuid4(), Santim(1), datetime(2026, 11, 18))  # noqa: DTZ001


async def test_concurrent_charges_never_pass_the_limit(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine, daily=1000)
    ok = 0

    async def one() -> None:
        nonlocal ok
        try:
            async with tx(app_engine) as conn:
                await charge_counters(conn, u, Santim(100), NOW)
            ok += 1
        except ProblemError:
            pass

    await asyncio.gather(*(one() for _ in range(30)))
    assert ok == 10
    assert await _counters(app_engine, u) == {"D:2026-11-18": 1000, "M:2026-11": 1000}


async def test_refused_charge_caught_and_committed_charges_nothing(app_engine: AsyncEngine) -> None:
    """B06: the counters are charged and checked in one statement; a refused charge is given back before the
    error is raised, so a caller that catches it and commits is never charged."""
    u = await _user(app_engine, daily=1000)
    async with tx(app_engine) as conn:
        await charge_counters(conn, u, Santim(600), NOW)
    async with tx(app_engine) as conn:  # commits despite the error
        with pytest.raises(ProblemError):
            await charge_counters(conn, u, Santim(401), NOW)
    assert await _counters(app_engine, u) == {"D:2026-11-18": 600, "M:2026-11": 600}
    async with tx(app_engine) as conn:
        snap = await charge_counters(conn, u, Santim(400), NOW)
    assert snap.today_spent_santim == 1000


async def test_refused_charge_on_fresh_user_committed_leaves_zero_rows(app_engine: AsyncEngine) -> None:
    u = await _user(app_engine, daily=100)
    async with tx(app_engine) as conn:
        with pytest.raises(ProblemError):
            await charge_counters(conn, u, Santim(101), NOW)
    assert await _counters(app_engine, u) == {"D:2026-11-18": 0, "M:2026-11": 0}
