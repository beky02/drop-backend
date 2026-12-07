"""B36: migration 0028 (plan D3, D4, D10): the prize content columns on `products` and their CHECKs, the wider
`products_items_valid`, the all-or-none item values and their sum, the small images and the spec order. The
CHECKs on the test database (at head); the refusal while a drop runs, the existing rows (no rewrite), and the
downgrade with its refusal on the migration database.

Postgres tests a row's CHECKs in the alphabetical order of their names, so a case meant for
`products_items_valid` gives its values a sum the reference price matches (`products_item_values_sum` sorts
first)."""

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

from app.shared.db import sqlstate_of
from app.shared.ids import uuid7
from tests._db import DbUrls, alembic_config

pytestmark = pytest.mark.slow

BEFORE = "0027_keys_unread"
CONTENT = "0028_product_content"
IMG = "https://cdn.example.et/p/a.webp"
IMG2 = "https://cdn.example.et/p/b.webp"
ITEM = {"qty": 1, "name": "Chair"}
HELPERS = ("all_https_image_urls", "kit_item_images", "kit_item_value_sum", "spec_keys_match")
VALUED = [
    {"qty": 2, "name": "TV", "note": "43 inch", "valueSantim": 100, "imageSmall": IMG},
    {"qty": 1, "name": "PS5", "valueSantim": 0},
]


async def _insert(engine: AsyncEngine, **cols: Any) -> None:
    """A product with the given columns (jsonb ones as JSON text, so any shape reaches the CHECK)."""
    values: dict[str, Any] = {
        "kind": "PRODUCT",
        "items": "[]",
        "specs": "{}",
        "images": [IMG],
        "image_small": None,
        "reference_price_santim": None,
        "description": None,
        "key_facts": "[]",
        "highlights": "[]",
        "business_ideas": "[]",
        "images_small": [],
        "spec_order": None,
        **cols,
    }
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO products (id, name, specs, condition, cost_santim, reference_evidence, stock, "
                "kind, items, images, image_small, reference_price_santim, description, key_facts, "
                "highlights, business_ideas, images_small, spec_order) "
                "VALUES (:id, 'P', CAST(:specs AS jsonb), 'NEW', 1, '{}', 1, :kind, CAST(:items AS jsonb), "
                ":images, :image_small, :reference_price_santim, :description, CAST(:key_facts AS jsonb), "
                "CAST(:highlights AS jsonb), CAST(:business_ideas AS jsonb), :images_small, :spec_order)"
            ),
            {"id": uuid7(), **values},
        )


def _kit(items: list[Any], reference: int | None = None) -> dict[str, Any]:
    return {"kind": "KIT", "items": json.dumps(items), "reference_price_santim": reference}


# ---------------------------------------------------------------- at head
@pytest.mark.parametrize(
    "cols",
    [
        {},  # the defaults (a product as 0027 wrote it)
        {"description": "x" * 600},
        {"description": "a\nb\nc\nd"},  # 3 breaks
        {"key_facts": json.dumps([{"value": "x" * 12, "label": "y" * 28}] * 4)},
        {"highlights": json.dumps([{"title": "x" * 40, "line": "y" * 120}] * 4)},
        {**_kit([ITEM, ITEM]), "business_ideas": json.dumps(["x" * 100] * 3)},
        {**_kit([ITEM, ITEM]), "key_facts": json.dumps([{"value": "8", "label": "items"}])},
        {"images": [IMG, IMG2], "image_small": IMG2, "images_small": [IMG2, IMG]},
        {"image_small": IMG2},  # an old product's: a small image, no list
        {"specs": '{"Screen": "55", "Brand": "LG"}', "spec_order": ["Screen", "Brand"]},
        {"specs": "{}", "spec_order": []},
        {"specs": '{"a": "1"}', "spec_order": None},  # before 0028: no order
        _kit(VALUED, 100),
        _kit([{**ITEM, "note": "x" * 80}, ITEM]),
        _kit([{**ITEM, "valueSantim": 1_000_000_000}, {**ITEM, "valueSantim": 5}], 1_000_000_005),
        _kit([ITEM, ITEM], 500),  # no values: the reference price stands alone
    ],
)
async def test_accepted(app_engine: AsyncEngine, cols: dict[str, Any]) -> None:
    await _insert(app_engine, **cols)


@pytest.mark.parametrize(
    ("cols", "constraint"),
    [
        ({"description": ""}, "products_description_valid"),
        ({"description": "x" * 601}, "products_description_valid"),
        ({"description": "a\nb\nc\nd\ne"}, "products_description_valid"),
        ({"description": "a\rb"}, "products_description_valid"),
        ({"description": "a\tb"}, "products_description_valid"),
        ({"description": "a\u2028b"}, "products_description_valid"),
        ({"key_facts": "{}"}, "products_key_facts_valid"),
        ({"key_facts": "null"}, "products_key_facts_valid"),
        ({"key_facts": json.dumps([{"value": "1", "label": "a"}] * 5)}, "products_key_facts_valid"),
        ({"key_facts": json.dumps([{"value": "x" * 13, "label": "a"}])}, "products_key_facts_valid"),
        ({"key_facts": json.dumps([{"value": "", "label": "a"}])}, "products_key_facts_valid"),
        ({"key_facts": json.dumps([{"value": "1"}])}, "products_key_facts_valid"),
        ({"key_facts": json.dumps([{"value": "1", "label": "a", "x": 1}])}, "products_key_facts_valid"),
        ({"key_facts": json.dumps([{"value": 55, "label": "a"}])}, "products_key_facts_valid"),
        ({"key_facts": json.dumps([{"value": "1", "label": "two\nlines"}])}, "products_key_facts_valid"),
        ({"key_facts": json.dumps(["55"])}, "products_key_facts_valid"),
        ({"highlights": json.dumps([{"title": "x" * 41, "line": "a"}])}, "products_highlights_valid"),
        ({"highlights": json.dumps([{"title": "a", "line": "y" * 121}])}, "products_highlights_valid"),
        ({"highlights": json.dumps([{"title": "a", "line": "b"}] * 5)}, "products_highlights_valid"),
        (
            {**_kit([ITEM, ITEM]), "highlights": json.dumps([{"title": "a", "line": "b"}])},
            "products_highlights_valid",
        ),  # a KIT's
        (
            {"business_ideas": json.dumps(["Charge per hour."])},
            "products_business_ideas_valid",
        ),  # a PRODUCT's
        ({**_kit([ITEM, ITEM]), "business_ideas": json.dumps(["a"] * 4)}, "products_business_ideas_valid"),
        ({**_kit([ITEM, ITEM]), "business_ideas": json.dumps(["x" * 101])}, "products_business_ideas_valid"),
        ({**_kit([ITEM, ITEM]), "business_ideas": json.dumps([""])}, "products_business_ideas_valid"),
        ({**_kit([ITEM, ITEM]), "business_ideas": json.dumps([3])}, "products_business_ideas_valid"),
        ({"images_small": [IMG, IMG2]}, "products_images_small_valid"),  # 2 for 1 image
        ({"images": [IMG, IMG2], "images_small": [IMG]}, "products_images_small_valid"),
        ({"images_small": ["http://cdn.example.et/a.webp"]}, "products_images_small_valid"),
        ({"images_small": ["https://cdn.example.et/" + "a" * 2048]}, "products_images_small_valid"),
        ({"images_small": [None]}, "products_images_small_valid"),
        ({"images_small": [IMG]}, "products_images_small_valid"),  # no image_small
        ({"image_small": IMG2, "images_small": [IMG]}, "products_images_small_valid"),  # another first
        ({"specs": '{"a": "1", "b": "2"}', "spec_order": ["a"]}, "products_spec_order_valid"),
        ({"specs": '{"a": "1", "b": "2"}', "spec_order": ["a", "a"]}, "products_spec_order_valid"),
        ({"specs": '{"a": "1", "b": "2"}', "spec_order": ["a", "c"]}, "products_spec_order_valid"),
        ({"specs": '{"a": "1"}', "spec_order": ["a", "b"]}, "products_spec_order_valid"),
        ({"specs": '{"a": "1"}', "spec_order": []}, "products_spec_order_valid"),
        ({"specs": '{"a": "1"}', "spec_order": ["a", None]}, "products_spec_order_valid"),
        (_kit([{**ITEM, "note": ""}, ITEM]), "products_items_valid"),
        (_kit([{**ITEM, "note": "x" * 81}, ITEM]), "products_items_valid"),
        (_kit([{**ITEM, "note": "two\nlines"}, ITEM]), "products_items_valid"),
        (_kit([{**ITEM, "note": None}, ITEM]), "products_items_valid"),  # a present key holds a value
        (_kit([{**ITEM, "valueSantim": -1}, {**ITEM, "valueSantim": 1}], 0), "products_items_valid"),
        (_kit([{**ITEM, "valueSantim": 1.5}, {**ITEM, "valueSantim": 1.5}], 3), "products_items_valid"),
        (_kit([{**ITEM, "valueSantim": "5"}, {**ITEM, "valueSantim": 1}], 1), "products_items_valid"),
        (
            _kit([{**ITEM, "valueSantim": 10**9 + 1}, {**ITEM, "valueSantim": 1}], 10**9 + 2),
            "products_items_valid",
        ),
        (_kit([{**ITEM, "imageSmall": 5}, ITEM]), "products_items_valid"),
        (_kit([{**ITEM, "icon": "tv"}, ITEM]), "products_items_valid"),
        (_kit([{**ITEM, "valueSantim": 5}, ITEM], 5), "products_item_values_all_or_none"),
        (_kit(VALUED, 99), "products_item_values_sum"),
        (_kit(VALUED, 101), "products_item_values_sum"),
        (_kit(VALUED), "products_item_values_sum"),  # values and no reference price
        (_kit([{**ITEM, "imageSmall": "http://x.example/a.webp"}, ITEM]), "products_item_images_valid"),
        (_kit([{**ITEM, "imageSmall": "https://x.example/a b.webp"}, ITEM]), "products_item_images_valid"),
    ],
)
async def test_refused(app_engine: AsyncEngine, cols: dict[str, Any], constraint: str) -> None:
    with pytest.raises(IntegrityError, match=constraint) as err:
        await _insert(app_engine, **cols)
    assert sqlstate_of(err.value) == "23514"


async def test_the_helpers_live_in_public(migrator_engine: AsyncEngine) -> None:
    """Security N2: created as `public.…`, whatever the migrator's search path."""
    async with migrator_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT proname, pronamespace::regnamespace::text FROM pg_proc WHERE proname = ANY(:n) "
                    "ORDER BY proname"
                ),
                {"n": list(HELPERS)},
            )
        ).all()
    assert [tuple(r) for r in rows] == [(name, "public") for name in sorted(HELPERS)]


async def test_the_columns_are_commented(migrator_engine: AsyncEngine) -> None:
    names = ("business_ideas", "description", "highlights", "images_small", "key_facts", "spec_order")
    async with migrator_engine.connect() as conn:
        comments = (
            await conn.execute(
                text(
                    "SELECT col_description('public.products'::regclass, attnum) FROM pg_attribute "
                    "WHERE attrelid = 'public.products'::regclass AND attname = ANY(:n) ORDER BY attname"
                ),
                {"n": list(names)},
            )
        ).scalars()
        assert [c.split(":")[0] for c in comments] == ["B36"] * len(names)


# ---------------------------------------------------------------- on the migration database
async def _as_admin(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            # as test_b33_migration: the append-only triggers would refuse the clean-up's TRUNCATE
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params or {})
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql, params))


def _version(urls: DbUrls) -> list[Any]:
    return _admin(urls, "SELECT version_num FROM alembic_version")


_OLD_PRODUCT = (
    "INSERT INTO products (id, name, specs, condition, cost_santim, reference_evidence, stock, category, "
    "kind, items, images) VALUES (:id, 'Old kit', '{\"b\": \"1\", \"a\": \"2\"}', 'NEW', 1, '{}', 1, "
    "'GAMING', 'KIT', "
    '\'[{"qty": 1, "name": "TV"}, {"qty": 2, "name": "Pad"}]\', \'{https://cdn.example.et/p/a.webp}\')'
)
# written as the superuser under `replica` (a LIVE row straight away, as test_b33_migration does)
_RUNNING_DROP = (
    "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, phases, "
    "max_duration_s, min_registrations, started_at, deadline_at, paused_total_ms) VALUES (:id, :p, :s, "
    "'2026-12-01T10:00:00Z', '2026-12-01T12:00:00Z', '{200}', '[]', 3600, 0, '2026-12-01T12:00:00Z', "
    "'2026-12-01T12:05:00Z', 0)"
)


@pytest.mark.parametrize("status", ["LIVE", "PAUSED"])
def test_upgrade_and_downgrade_refuse_while_a_drop_runs(db_urls: DbUrls, status: str) -> None:
    """As 0025: 0028 holds `products`, which the gateway's snapshot joins: between drops only, refused
    (55006) before any lock is queued; applied once no drop runs."""
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        product, drop = uuid.uuid4(), uuid.uuid4()
        _admin(db_urls, _OLD_PRODUCT, {"id": product})
        _admin(db_urls, _RUNNING_DROP, {"id": drop, "p": product, "s": status})
        with pytest.raises(DBAPIError, match="apply or undo 0028 between drops") as err:
            command.upgrade(cfg, CONTENT)
        assert sqlstate_of(err.value) == "55006" and _version(db_urls) == [(BEFORE,)]
        _admin(db_urls, "UPDATE drops SET status = 'CANCELLED' WHERE id = :d", {"d": drop})
        command.upgrade(cfg, CONTENT)
        _admin(db_urls, "UPDATE drops SET status = :s WHERE id = :d", {"s": status, "d": drop})
        with pytest.raises(DBAPIError, match="apply or undo 0028 between drops"):
            command.downgrade(cfg, BEFORE)
        assert _version(db_urls) == [(CONTENT,)]
    finally:
        _admin(db_urls, "TRUNCATE products CASCADE")
        command.downgrade(cfg, "base")


def test_existing_rows_read_empty_and_downgrade_refuses_content_then_goes(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        old = uuid.uuid4()
        _admin(db_urls, _OLD_PRODUCT, {"id": old})
        filenode = "SELECT pg_relation_filenode('products')"
        before = _admin(db_urls, filenode)
        command.upgrade(cfg, CONTENT)
        assert _admin(db_urls, filenode) == before  # concurrency NIT 3: no table rewrite
        rows = _admin(
            db_urls,
            "SELECT description, key_facts, highlights, business_ideas, images_small, spec_order "
            "FROM products",
        )
        assert rows == [(None, [], [], [], [], None)]  # no rewrite: the defaults, no key order
        content = [
            "UPDATE products SET description = 'About' WHERE id = :i",
            'UPDATE products SET key_facts = \'[{"value": "8", "label": "items"}]\' WHERE id = :i',
            "UPDATE products SET business_ideas = '[\"Charge per hour.\"]' WHERE id = :i",
            "UPDATE products SET images_small = images, image_small = images[1] WHERE id = :i",
            'UPDATE products SET items = \'[{"qty": 1, "name": "TV", "note": "43 inch"}, '
            '{"qty": 2, "name": "Pad"}]\' WHERE id = :i',
        ]
        for change in content:
            _admin(db_urls, change, {"i": old})
            with pytest.raises(DBAPIError, match="0027's catalogue can't hold it") as err:
                command.downgrade(cfg, BEFORE)
            assert sqlstate_of(err.value) == "23514" and _version(db_urls) == [(CONTENT,)]
            _admin(
                db_urls,
                "UPDATE products SET description = NULL, key_facts = '[]', business_ideas = '[]', "
                'images_small = \'{}\', items = \'[{"qty": 1, "name": "TV"}, {"qty": 2, "name": "Pad"}]\' '
                "WHERE id = :i",
                {"i": old},
            )
        # a key order alone doesn't refuse: dropping it loses only the display order
        _admin(db_urls, "UPDATE products SET spec_order = '{b,a}' WHERE id = :i", {"i": old})
        command.downgrade(cfg, BEFORE)
        columns = _admin(
            db_urls,
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'products' "
            "AND column_name IN ('description', 'key_facts', 'highlights', 'business_ideas', 'images_small', "
            "'spec_order')",
        )
        functions = _admin(
            db_urls, "SELECT proname FROM pg_proc WHERE proname = ANY(:n)", {"n": list(HELPERS)}
        )
        assert (columns, functions) == ([], [])
        with pytest.raises(
            DBAPIError, match="products_items_valid"
        ):  # 0025's CHECK is back: {qty, name} only
            _admin(
                db_urls,
                'UPDATE products SET items = \'[{"qty": 1, "name": "TV", "note": "x"}, '
                '{"qty": 2, "name": "Pad"}]\' WHERE id = :i',
                {"i": old},
            )
        command.upgrade(cfg, CONTENT)  # and up again over the old rows
        assert _version(db_urls) == [(CONTENT,)]
    finally:
        _admin(db_urls, "TRUNCATE products CASCADE")
        command.downgrade(cfg, "base")
