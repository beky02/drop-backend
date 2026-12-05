"""B33: migration 0025 (plan §2, criteria 2d, 2f): `products.kind` and `products.items` with their CHECKs, and
the wider `products_category_valid`. The CHECKs on the test database (at head); the backfill of existing rows,
the downgrade and its refusal on the migration database."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.modules.drops.products import CATEGORIES
from app.shared.db import sqlstate_of
from app.shared.ids import uuid7
from tests._db import DbUrls, alembic_config
from tests._drops import insert_product

pytestmark = pytest.mark.slow

BEFORE = "0024_refund_needs_cancel"
KINDS = "0025_product_kinds"
GAME_ZONE = [
    {"qty": 2, "name": "55-inch TV"},
    {"qty": 2, "name": "PS5 console"},
    {"qty": 4, "name": "Controller"},
]
OK_ITEM = {"qty": 1, "name": "Chair"}


async def _insert_raw(engine: AsyncEngine, kind: str, items: str) -> None:
    """A product with `items` as raw JSON text (so a non-array or a bad element reaches the CHECK)."""
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO products (id, name, specs, condition, cost_santim, reference_evidence, stock, "
                "kind, items) VALUES (:id, 'Kit', '{}', 'NEW', 1, '{}', 1, :kind, CAST(:items AS jsonb))"
            ),
            {"id": uuid7(), "kind": kind, "items": items},
        )


# ---------------------------------------------------------------- at head
async def test_a_product_and_a_kit_are_stored(app_engine: AsyncEngine) -> None:
    async with app_engine.begin() as conn:
        plain = await insert_product(conn)
        kit = await insert_product(conn, category="GAMING", kind="KIT", items=GAME_ZONE)
        rows = {
            r.id: (r.kind, r.items) for r in await conn.execute(text("SELECT id, kind, items FROM products"))
        }
    assert rows[plain] == ("PRODUCT", [])  # the defaults
    assert rows[kit] == ("KIT", GAME_ZONE)  # in order
    await _insert_raw(app_engine, "KIT", json.dumps([OK_ITEM] * 12))  # 12 items, names may repeat
    await _insert_raw(app_engine, "KIT", json.dumps([{"qty": 99, "name": "x" * 120}, OK_ITEM]))


@pytest.mark.parametrize(
    ("kind", "items", "constraint"),
    [
        ("BUNDLE", json.dumps(GAME_ZONE), "products_kind_valid"),  # items a kit's, so only the kind fails
        ("kit", json.dumps(GAME_ZONE), "products_kind_valid"),
        ("PRODUCT", json.dumps(GAME_ZONE), "products_items_valid"),  # a product has no items
        ("PRODUCT", "{}", "products_items_valid"),
        ("KIT", "[]", "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM]), "products_items_valid"),  # one item
        ("KIT", json.dumps([OK_ITEM] * 13), "products_items_valid"),
        ("KIT", '{"qty": 1, "name": "TV"}', "products_items_valid"),  # not an array
        ("KIT", '"TV"', "products_items_valid"),
        ("KIT", "null", "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM, {"qty": 0, "name": "TV"}]), "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM, {"qty": 100, "name": "TV"}]), "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM, {"qty": 1.5, "name": "TV"}]), "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM, {"qty": "2", "name": "TV"}]), "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM, {"name": "TV"}]), "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM, {"qty": 2}]), "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM, {"qty": 2, "name": 3}]), "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM, {"qty": 2, "name": "TV", "price": 5}]), "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM, {"qty": 2, "name": ""}]), "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM, {"qty": 2, "name": "x" * 121}]), "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM, {"qty": 2, "name": "two\nlines"}]), "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM, [OK_ITEM]]), "products_items_valid"),  # strict: never unwrapped
        ("KIT", json.dumps([OK_ITEM, None]), "products_items_valid"),
        ("KIT", json.dumps([OK_ITEM, "PS5"]), "products_items_valid"),
    ],
)
async def test_kind_and_items_checks(app_engine: AsyncEngine, kind: str, items: str, constraint: str) -> None:
    with pytest.raises(IntegrityError, match=constraint) as err:
        await _insert_raw(app_engine, kind, items)
    assert sqlstate_of(err.value) == "23514"


async def test_new_categories_accepted(app_engine: AsyncEngine) -> None:
    for category in CATEGORIES:  # 0015's five and B33's five
        async with app_engine.begin() as conn:
            await insert_product(conn, category=category)
    for bad in ("gaming", "KITS", "CAR"):
        with pytest.raises(IntegrityError, match="products_category_valid"):
            async with app_engine.begin() as conn:
                await insert_product(conn, category=bad)


async def test_the_columns_are_commented(migrator_engine: AsyncEngine) -> None:
    async with migrator_engine.connect() as conn:
        comments = (
            await conn.execute(
                text(
                    "SELECT col_description('public.products'::regclass, attnum) FROM pg_attribute "
                    "WHERE attrelid = 'public.products'::regclass AND attname IN ('kind', 'items') "
                    "ORDER BY attname"
                )
            )
        ).scalars()
        assert [c.split(":")[0] for c in comments] == ["B33", "B33"]


# ---------------------------------------------------------------- on the migration database
async def _as_admin(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            # as test_b26_migration: the append-only triggers would refuse the clean-up's TRUNCATE (CHECKs
            # still apply under `replica`)
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params or {})
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql, params))


_OLD_PRODUCT = (
    "INSERT INTO products (id, name, specs, condition, cost_santim, reference_evidence, stock, category) "
    "VALUES (:id, 'Old phone', '{}', 'NEW', 1, '{}', 1, 'PHONE')"
)


def _version(urls: DbUrls) -> list[Any]:
    return _admin(urls, "SELECT version_num FROM alembic_version")


# written as the superuser under `replica` (a LIVE row straight away, as test_b26_migration does)
_RUNNING_DROP = (
    "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, phases, "
    "max_duration_s, min_registrations, started_at, deadline_at, paused_total_ms) VALUES (:id, :p, :s, "
    "'2026-12-01T10:00:00Z', '2026-12-01T12:00:00Z', '{200}', '[]', 3600, 0, '2026-12-01T12:00:00Z', "
    "'2026-12-01T12:05:00Z', 0)"
)


@pytest.mark.parametrize("status", ["LIVE", "PAUSED"])
def test_upgrade_and_downgrade_refuse_while_a_drop_runs(db_urls: DbUrls, status: str) -> None:
    """Concurrency review MINOR 1: 0025 holds `products`, which the gateway's snapshot joins: between drops
    only, refused (55006) before any lock is queued; applied once no drop runs."""
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        product, drop = uuid.uuid4(), uuid.uuid4()
        _admin(db_urls, _OLD_PRODUCT, {"id": product})
        _admin(db_urls, _RUNNING_DROP, {"id": drop, "p": product, "s": status})
        with pytest.raises(DBAPIError, match="apply or undo 0025 between drops") as err:
            command.upgrade(cfg, KINDS)
        assert sqlstate_of(err.value) == "55006" and _version(db_urls) == [(BEFORE,)]
        _admin(db_urls, "UPDATE drops SET status = 'CANCELLED' WHERE id = :d", {"d": drop})
        command.upgrade(cfg, KINDS)
        _admin(db_urls, "UPDATE drops SET status = :s WHERE id = :d", {"s": status, "d": drop})
        with pytest.raises(DBAPIError, match="apply or undo 0025 between drops"):
            command.downgrade(cfg, BEFORE)
        assert _version(db_urls) == [(KINDS,)]
    finally:
        _admin(db_urls, "TRUNCATE products CASCADE")
        command.downgrade(cfg, "base")


def test_existing_rows_become_products(db_urls: DbUrls) -> None:
    """Criterion 2d: a product written at 0024 reads PRODUCT with `[]` once 0025 is applied (no rewrite)."""
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        old = uuid.uuid4()
        _admin(db_urls, _OLD_PRODUCT, {"id": old})
        command.upgrade(cfg, KINDS)
        rows = _admin(db_urls, "SELECT kind, items FROM products WHERE id = :i", {"i": old})
        assert rows == [("PRODUCT", [])]
    finally:
        _admin(db_urls, "TRUNCATE products CASCADE")
        command.downgrade(cfg, "base")


def test_downgrade_refuses_a_kit_or_a_new_category_then_goes(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, KINDS)
    try:
        for kind, items, category in (("KIT", json.dumps(GAME_ZONE), "OTHER"), ("PRODUCT", "[]", "BARBER")):
            row = uuid.uuid4()
            _admin(
                db_urls,
                "INSERT INTO products (id, name, specs, condition, cost_santim, reference_evidence, stock, "
                "category, kind, items) VALUES (:id, 'New', '{}', 'NEW', 1, '{}', 1, :c, :k, "
                "CAST(:items AS jsonb))",
                {"id": row, "c": category, "k": kind, "items": items},
            )
            with pytest.raises(DBAPIError, match="0015's catalogue can't hold it") as err:
                command.downgrade(cfg, BEFORE)
            assert sqlstate_of(err.value) == "23514"
            assert _version(db_urls) == [(KINDS,)]  # nothing changed
            _admin(db_urls, "DELETE FROM products WHERE id = :i", {"i": row})
        _admin(db_urls, _OLD_PRODUCT, {"id": uuid.uuid4()})  # a plain product of an old category stays
        command.downgrade(cfg, BEFORE)
        columns = _admin(
            db_urls,
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'products' "
            "AND column_name IN ('kind', 'items')",
        )
        assert columns == []
        with pytest.raises(DBAPIError, match="products_category_valid"):  # 0015's CHECK is back
            _admin(db_urls, _OLD_PRODUCT.replace("'PHONE'", "'GAMING'"), {"id": uuid.uuid4()})
        command.upgrade(cfg, KINDS)  # and up again over the old rows
        assert _admin(db_urls, "SELECT DISTINCT kind FROM products") == [("PRODUCT",)]
    finally:
        _admin(db_urls, "TRUNCATE products CASCADE")
        command.downgrade(cfg, "base")
