"""B19a: migration 0015 (plan §3.2, criteria 1, 5, 8): every drop has a code the database gives, unique and
never changed; products carry a category and two https image sizes. Constraints are checked on the test
database (at head); the backfill and the downgrade on the migration database."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.drop_codes import PATTERN
from app.shared.db import sqlstate_of
from tests._db import DbUrls, alembic_config
from tests._drops import insert_drop, insert_product

pytestmark = pytest.mark.slow

BEFORE = "0014_phone_login"
CODES = "0015_drop_codes_catalogue"


async def _code(engine: AsyncEngine, drop_id: uuid.UUID) -> str:
    async with engine.connect() as conn:
        return str(
            (await conn.execute(text("SELECT code FROM drops WHERE id = :d"), {"d": drop_id})).scalar_one()
        )


async def test_insert_gets_a_code(app_engine: AsyncEngine) -> None:
    async with app_engine.begin() as conn:
        product = await insert_product(conn)
        drops = [(await insert_drop(conn, product, status="DRAFT"))[0] for _ in range(20)]
    codes = [await _code(app_engine, d) for d in drops]
    assert all(PATTERN.fullmatch(c) for c in codes)
    assert len(set(codes)) == len(codes)


async def test_codes_are_unique(app_engine: AsyncEngine) -> None:
    async with app_engine.begin() as conn:
        product = await insert_product(conn)
        await insert_drop(conn, product, code="DR-7K2Q9")
    with pytest.raises(IntegrityError, match="drops_code_uq"):
        async with app_engine.begin() as conn:
            await insert_drop(conn, product, code="DR-7K2Q9")


@pytest.mark.parametrize("status", ["DRAFT", "SCHEDULED"])
async def test_code_never_changes(app_engine: AsyncEngine, status: str) -> None:
    async with app_engine.begin() as conn:
        drop_id, _ = await insert_drop(conn, await insert_product(conn), status=status)
    before = await _code(app_engine, drop_id)
    with pytest.raises(DBAPIError, match="a drop's code never changes") as err:
        async with app_engine.begin() as conn:
            await conn.execute(text("UPDATE drops SET code = 'DR-00000' WHERE id = :d"), {"d": drop_id})
    assert sqlstate_of(err.value) == "23514"  # check_violation
    async with app_engine.begin() as conn:  # the same code written back is no change
        await conn.execute(
            text("UPDATE drops SET code = code, version = version + 1 WHERE id = :d"), {"d": drop_id}
        )
    assert await _code(app_engine, drop_id) == before


@pytest.mark.parametrize("code", ["DR-7K2QU", "dr-7k2q9", "7K2Q9", "DR-7K2Q", "DR-7K2Q9X"])
async def test_code_pattern_enforced(app_engine: AsyncEngine, code: str) -> None:
    async with app_engine.begin() as conn:
        product = await insert_product(conn)
    with pytest.raises(IntegrityError, match="drops_code_valid"):
        async with app_engine.begin() as conn:
            await insert_drop(conn, product, code=code)


async def test_category_defaults_to_other_and_is_checked(app_engine: AsyncEngine) -> None:
    async with app_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO products (id, name, specs, condition, cost_santim, reference_evidence, "
                "retailer_reference, stock) VALUES (:id, 'Plain', '{}', 'NEW', 100, '{}', 'r', 1)"
            ),
            {"id": uuid.uuid4()},
        )
        assert (await conn.execute(text("SELECT category FROM products"))).scalar_one() == "OTHER"
    for category in ("PHONE", "TV", "APPLIANCE", "AIRTIME", "OTHER"):
        async with app_engine.begin() as conn:
            await insert_product(conn, category=category)
    with pytest.raises(IntegrityError, match="products_category_valid"):
        async with app_engine.begin() as conn:
            await insert_product(conn, category="phone")


@pytest.mark.parametrize("column", ["image_small", "image_medium"])
@pytest.mark.parametrize(
    "url",
    [
        "http://cdn.drop.example/a.webp",
        "https://",
        "https:///x.webp",  # no host
        "https://cdn.drop.example",  # no path
        "https://a b.webp",
        "https://x/a b.webp",
        'https://x/a.webp"><b>',  # security review N2: nothing an attribute or CSS url() would break on
        "https://x/a.webp')",
        "https://x/\u202ea.webp",  # a bidi override
        "https://x/\u200ba.webp",  # zero width
        "https://x/\ta.webp",
        "ftp://x/a.webp",
        "javascript:alert(1)//https://x/",
        "https://x/" + "a" * 2039,  # 2,049 characters
    ],
)
async def test_image_sizes_must_be_https(app_engine: AsyncEngine, column: str, url: str) -> None:
    with pytest.raises(IntegrityError, match=f"products_{column}_https"):
        async with app_engine.begin() as conn:
            if column == "image_small":
                await insert_product(conn, image_small=url)
            else:
                await insert_product(conn, image_medium=url)


async def test_image_sizes_take_https_urls(app_engine: AsyncEngine) -> None:
    async with app_engine.begin() as conn:
        await insert_product(
            conn, image_small="https://cdn.drop.example/a-160.webp", image_medium="https://x/" + "a" * 2038
        )
        await insert_product(
            conn,
            image_small="https://cdn.drop.example:8443/p/a%20b-160.webp?v=2&w=160",
            image_medium="https://cdn-2.drop.example/p/a_b~c-720.webp",
        )


async def test_drop_code_is_hardened(migrator_engine: AsyncEngine) -> None:
    async with migrator_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT p.proname, p.proconfig, p.prosecdef, pg_get_userbyid(p.proowner), "
                    "has_function_privilege('drop_app', p.oid, 'EXECUTE'), "
                    "has_function_privilege('drop_readonly', p.oid, 'EXECUTE') "
                    "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'public' AND p.proname IN ('drop_code', 'forbid_drop_code_change') "
                    "ORDER BY p.proname"
                )
            )
        ).all()
    assert [tuple(r) for r in rows] == [
        ("drop_code", ["search_path=pg_catalog, pg_temp"], False, "drop_migrator", True, False),
        (
            "forbid_drop_code_change",
            ["search_path=pg_catalog, pg_temp"],
            False,
            "drop_migrator",
            False,
            False,
        ),
    ]


async def test_the_bid_update_never_fires_the_code_guard(migrator_engine: AsyncEngine) -> None:
    """`UPDATE OF code`: an UPDATE that doesn't name `code` (a bid's) never runs the trigger (plan §3.2)."""
    async with migrator_engine.connect() as conn:
        definition = (
            await conn.execute(
                text("SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname = 'drops_code_frozen'")
            )
        ).scalar_one()
    assert "BEFORE UPDATE OF code ON public.drops" in definition
    assert "WHEN ((new.code IS DISTINCT FROM old.code))" in definition


async def test_seed_products_carry_the_catalogue(app_engine: AsyncEngine, paid_flags_on: DbUrls) -> None:
    from tools.seed import seed

    summary = await seed(app_engine, env="test")
    async with app_engine.connect() as conn:
        products = (
            await conn.execute(
                text("SELECT category, image_small, image_medium FROM products ORDER BY category")
            )
        ).all()
        rows = await conn.execute(
            text("SELECT id, code FROM drops WHERE id = ANY(:i)"), {"i": list(summary.drops.values())}
        )
        codes: dict[uuid.UUID, str] = {row.id: row.code for row in rows}
    assert [p[0] for p in products] == ["PHONE", "TV"]
    assert all(str(p[1]).endswith("-160.webp") and str(p[2]).endswith("-720.webp") for p in products)
    assert summary.codes == {name: codes[d] for name, d in summary.drops.items()}


# ---------------------------------------------------------------- on the migration database
async def _as_admin(url: str, sql: str) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql))
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql))


_PRODUCT = (
    "INSERT INTO products (id, name, specs, condition, cost_santim, reference_evidence, retailer_reference, "
    "stock, images) VALUES ('00000000-0000-4000-8000-000000000001', 'Old', '{}', 'NEW', 100, '{}', 'r', 1, "
    "ARRAY['https://cdn.drop.example/old.webp'])"
)
_DROPS = (
    "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, phases, "
    "max_duration_s, min_registrations, entry_fee_santim) SELECT gen_random_uuid(), "
    "'00000000-0000-4000-8000-000000000001', s, "
    "date_trunc('milliseconds', now()) + i * interval '1 day', "
    "date_trunc('milliseconds', now()) + (i + 1) * interval '1 day', ARRAY[100, 200], "
    '\'[{"from_s": 0, "reset_s": 300}]\', 10800, 2, 1000 '
    "FROM generate_series(1, 300) AS i, unnest(ARRAY['DRAFT', 'SCHEDULED', 'CANCELLED']) AS s"
)


def test_upgrade_backfills_every_drop(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        _admin(db_urls, _PRODUCT)
        _admin(db_urls, _DROPS)
        command.upgrade(cfg, CODES)
        codes = [str(r[0]) for r in _admin(db_urls, "SELECT code FROM drops")]
        assert len(codes) == 900 and len(set(codes)) == 900
        assert all(PATTERN.fullmatch(c) for c in codes)
        assert _admin(db_urls, "SELECT category, image_small, image_medium FROM products") == [
            ("OTHER", None, None)
        ]
    finally:
        _admin(db_urls, "TRUNCATE products CASCADE")
        command.downgrade(cfg, "base")


@pytest.mark.parametrize("status", ["LIVE", "PAUSED"])
def test_upgrade_refuses_while_a_drop_runs(db_urls: DbUrls, status: str) -> None:
    """Concurrency review MINOR 3: every bid would wait on `drops` while 0015 ran (and be refused late)."""
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        _admin(db_urls, _PRODUCT)
        _admin(db_urls, _DROPS)
        _admin(db_urls, f"UPDATE drops SET status = '{status}' WHERE id = (SELECT id FROM drops LIMIT 1)")
        with pytest.raises(Exception, match="apply 0015 between drops"):
            command.upgrade(cfg, CODES)
        assert _admin(db_urls, "SELECT version_num FROM alembic_version") == [(BEFORE,)]
        _admin(db_urls, f"UPDATE drops SET status = 'CANCELLED' WHERE status = '{status}'")
        command.upgrade(cfg, CODES)  # between drops it applies
        assert _admin(db_urls, "SELECT count(DISTINCT code) FROM drops") == [(900,)]
    finally:
        _admin(db_urls, "TRUNCATE products CASCADE")
        command.downgrade(cfg, "base")


def test_downgrade_drops_the_columns(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, CODES)
    try:
        _admin(db_urls, _PRODUCT)
        _admin(db_urls, _DROPS)
        command.downgrade(cfg, BEFORE)
        assert (
            _admin(
                db_urls,
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name IN ('drops', 'products') "
                "AND column_name IN ('code', 'category', 'image_small', 'image_medium')",
            )
            == []
        )
        assert (
            _admin(
                db_urls,
                "SELECT proname FROM pg_proc WHERE proname IN ('drop_code', 'forbid_drop_code_change')",
            )
            == []
        )
        command.upgrade(cfg, CODES)  # and up again over the same rows
        assert _admin(db_urls, "SELECT count(DISTINCT code) FROM drops") == [(900,)]
    finally:
        _admin(db_urls, "TRUNCATE products CASCADE")
        command.downgrade(cfg, "base")
