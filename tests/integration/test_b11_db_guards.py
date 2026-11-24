"""B11 (migration 0012) guards in the database itself: what the app role may do to support cases and published
roots, what the read-only role may read, and the CHECKs behind the API's own validation."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared.ids import uuid7
from tests._db import insert_user
from tests._drops import insert_drop, insert_product

pytestmark = pytest.mark.slow
ROOT = "sha256('r'::bytea)"


async def _case(engine: AsyncEngine, **cols: object) -> None:
    async with engine.begin() as conn:
        user = await insert_user(conn)
        values = {"id": uuid7(), "u": user, "c": "OTHER", "m": "help", **cols}
        await conn.execute(
            text(
                "INSERT INTO support_cases (id, user_id, category, message, bid_ids) "
                "VALUES (:id, :u, :c, :m, CAST(:b AS uuid[]))"
            ),
            {"b": [], **values},
        )


async def test_readonly_cannot_read_support_message(
    app_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _case(app_engine)
    for column in ("message", "*"):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with readonly_engine.connect() as conn:
                await conn.execute(text(f"SELECT {column} FROM support_cases"))
    async with readonly_engine.connect() as conn:  # what reports and invariants need still reads
        found = await conn.execute(
            text("SELECT id, user_id, category, drop_id, bid_ids, status, created_at FROM support_cases")
        )
        assert len(found.all()) == 1


@pytest.mark.parametrize("sql", ["UPDATE support_cases SET status = 'OPEN'", "DELETE FROM support_cases"])
async def test_app_cannot_change_cases(app_engine: AsyncEngine, sql: str) -> None:
    await _case(app_engine)
    with pytest.raises(DBAPIError, match="permission denied"):
        async with app_engine.begin() as conn:
            await conn.execute(text(sql))


@pytest.mark.parametrize(
    "cols",
    [
        {"m": "   "},
        {"m": ""},
        {"m": "x" * 2001},
        {"c": "REFUND"},
        {"b": [uuid7() for _ in range(11)]},
    ],
    ids=["spaces", "empty", "too-long", "category", "11-bids"],
)
async def test_case_checks(app_engine: AsyncEngine, cols: dict[str, object]) -> None:
    with pytest.raises(DBAPIError, match="check constraint"):
        await _case(app_engine, **cols)


async def test_a_drop_is_in_one_root_only(app_engine: AsyncEngine) -> None:
    async with app_engine.begin() as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn))
        for day in (date(2026, 11, 1), date(2026, 11, 2)):
            await conn.execute(
                text(f"INSERT INTO daily_roots (day, root_hash, drop_count) VALUES (:day, {ROOT}, 1)"),
                {"day": day},
            )
        await conn.execute(
            text(
                f"INSERT INTO daily_root_drops (day, drop_id, final_hash, status, ended_at) "
                f"VALUES ('2026-11-01', :d, {ROOT}, 'NO_WINNER', '2026-11-01 12:00:00+03')"
            ),
            {"d": drop},
        )
    with pytest.raises(DBAPIError, match="duplicate key"):
        async with app_engine.begin() as conn:
            await conn.execute(
                text(
                    f"INSERT INTO daily_root_drops (day, drop_id, final_hash, status, ended_at) "
                    f"VALUES ('2026-11-02', :d, {ROOT}, 'NO_WINNER', '2026-11-02 12:00:00+03')"
                ),
                {"d": drop},
            )
    with pytest.raises(DBAPIError, match="check constraint"):
        async with app_engine.begin() as conn:
            await conn.execute(
                text("INSERT INTO daily_roots (day, root_hash, drop_count) VALUES ('2026-11-03', 'x', 0)")
            )


async def test_a_drop_is_listed_only_on_the_addis_day_it_ended(app_engine: AsyncEngine) -> None:
    """Review C8: the CHECK reads `ended_at` at UTC+03:00 (the INTERVAL form: a text '+03:00' is POSIX
    UTC-3)."""
    async with app_engine.begin() as conn:
        late, early = (
            (await insert_drop(conn, await insert_product(conn)))[0],
            (await insert_drop(conn, await insert_product(conn)))[0],
        )
        await conn.execute(
            text(f"INSERT INTO daily_roots (day, root_hash, drop_count) VALUES ('2026-11-02', {ROOT}, 1)")
        )
        await conn.execute(  # 21:00:00.000 UTC on the 1st is 00:00 Addis on the 2nd
            text(
                f"INSERT INTO daily_root_drops (day, drop_id, final_hash, status, ended_at) "
                f"VALUES ('2026-11-02', :d, {ROOT}, 'NO_WINNER', '2026-11-01 21:00:00+00')"
            ),
            {"d": late},
        )
    with pytest.raises(DBAPIError, match="check constraint"):
        async with app_engine.begin() as conn:  # 20:59:59.999 UTC on the 1st is still the 1st in Addis
            await conn.execute(
                text(
                    f"INSERT INTO daily_root_drops (day, drop_id, final_hash, status, ended_at) "
                    f"VALUES ('2026-11-02', :d, {ROOT}, 'NO_WINNER', '2026-11-01 20:59:59.999+00')"
                ),
                {"d": early},
            )
