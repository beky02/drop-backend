"""B33: business kits on `products` (V3 Home; plan §2, D1–D4).

Revision ID: 0025_product_kinds
Revises: 0024_refund_needs_cancel
Create Date: 2026-12-05

0001–0024 are committed, so they are never edited (CLAUDE.md). The board held 0025 for B12e, which hasn't
started: B33 takes it so the chain stays one line in number order, and B12e takes 0026 (plan D1).

- **`products.kind text NOT NULL DEFAULT 'PRODUCT'`** + `products_kind_valid` (`PRODUCT` | `KIT`, the
  contract's `ProductKind`). A constant default changes the catalogue only (no rewrite); every existing
  product is a PRODUCT.
- **`products.items jsonb NOT NULL DEFAULT '[]'`** (plan D2: jsonb, not a table; items are always read
  with their product, never queried apart) + `products_items_valid`, one `CASE` so `jsonb_array_length` never
  sees a non-array (a `CASE`'s branches run in order; `AND` promises no order): not an array → refused; a
  PRODUCT → exactly `[]`; a KIT → 2–12 elements, each exactly `{qty, name}` with a whole-number `qty` 1–99 and
  a `name` of 1–120 characters without a line feed (`jsonb_path_exists`, as 0003's
  `products_specs_flat_strings`). The admin schema checks the rest, as for every product text (B29): one line
  (no CR or U+2028/9 either), no blanks at either end and no personal data, links or control characters.
- **`products_category_valid`** (0015) is dropped and added again with GAMING, BARBER, CAFE, JUICE and
  TAILORING (the contract's `ProductCategory`, plan D3); every old value stays.
- **Locks:** one transaction, so the first ALTER's ACCESS EXCLUSIVE lock on `products` is held to the commit;
  the CHECKs scan the catalogue once (hundreds of rows: milliseconds). The bid, the join and the close don't
  read `products`; the gateway's snapshot (`_LIVE_VIEW`), the drop reads, `/winners`, drop create and publish
  wait for those milliseconds. `lock_timeout` 2 s: behind a long transaction the deploy fails fast (retry on
  55P03) rather than queue those readers. Apply it between drops. `products` is in `tools/selection.py`
  `BID_TABLES` (B13d): the gate runs every perf test for it (owed, BACKLOG §3).
- Grants: table-level on `products` (0001), so the new columns need none.
- **Downgrade** refuses (23514) while a KIT or a product of a new category exists: 0015's CHECK would refuse
  the category and a kit would lose its items. Otherwise it restores 0015's CHECK and drops the two columns.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from alembic import op

revision: str = "0025_product_kinds"
down_revision: str | None = "0024_refund_needs_cancel"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_CATEGORIES: Final = ("PHONE", "TV", "APPLIANCE", "AIRTIME", "OTHER")  # 0015
NEW_CATEGORIES: Final = ("GAMING", "BARBER", "CAFE", "JUICE", "TAILORING")  # written out in `_KITS_OR_NEW`
CATEGORIES: Final = OLD_CATEGORIES + NEW_CATEGORIES  # = contract ProductCategory
KINDS: Final = ("PRODUCT", "KIT")  # = contract ProductKind
KIT_MIN_ITEMS: Final = 2
KIT_MAX_ITEMS: Final = 12
ITEM_QTY_MAX: Final = 99
NAME_MAX: Final = 120  # a product name's (0003 has no CHECK on `name`; the admin schema's bound)


def _in(values: tuple[str, ...]) -> str:
    return ",".join(f"'{v}'" for v in values)


# An element that isn't exactly {qty, name}: a whole-number qty 1–99 and a name of 1–120 characters without a
# line feed (`.` matches no newline without the "s" flag). Strict mode, so a nested array isn't unwrapped; a
# key is found through `keyvalue()`, since in strict mode a missing key is an error and an error in a filter
# selects nothing (the first true term of the `||` wins before a later term can fail).
_BAD_ITEM: Final = (
    'strict $[*] ? (@.type() != "object" || !(exists(@.keyvalue() ? (@.key == "qty"))) '
    '|| !(exists(@.keyvalue() ? (@.key == "name"))) '
    '|| exists(@.keyvalue() ? (@.key != "qty" && @.key != "name")) '
    f'|| @.qty.type() != "number" || @.qty < 1 || @.qty > {ITEM_QTY_MAX} || @.qty.floor() != @.qty '
    f'|| @.name.type() != "string" || !(@.name like_regex "^.{{1,{NAME_MAX}}}$"))'
)
_CATEGORY_CHECK: Final = (
    "ALTER TABLE products ADD CONSTRAINT products_category_valid CHECK (category IN ({}))"
)

UPGRADE: Final = (
    "SET LOCAL lock_timeout = '2s'",
    "ALTER TABLE products ADD COLUMN kind text NOT NULL DEFAULT 'PRODUCT', "
    "ADD COLUMN items jsonb NOT NULL DEFAULT '[]'::jsonb",
    f"ALTER TABLE products ADD CONSTRAINT products_kind_valid CHECK (kind IN ({_in(KINDS)}))",
    "ALTER TABLE products ADD CONSTRAINT products_items_valid CHECK (CASE "
    "WHEN jsonb_typeof(items) IS DISTINCT FROM 'array' THEN false "
    "WHEN kind = 'PRODUCT' THEN items = '[]'::jsonb "
    f"ELSE jsonb_array_length(items) BETWEEN {KIT_MIN_ITEMS} AND {KIT_MAX_ITEMS} "
    f"AND NOT jsonb_path_exists(items, '{_BAD_ITEM}') END)",
    "ALTER TABLE products DROP CONSTRAINT products_category_valid",
    _CATEGORY_CHECK.format(_in(CATEGORIES)),
    "COMMENT ON COLUMN products.kind IS 'B33: PRODUCT, or KIT (a business kit of 2-12 items, won whole)'",
    "COMMENT ON COLUMN products.items IS 'B33: a KIT''s items [{qty, name}] in order; [] for a PRODUCT'",
)

# The refusal's test, written out (fixed SQL): the kits and the five B33 categories
_KITS_OR_NEW: Final = """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.products WHERE kind <> 'PRODUCT'
                 OR category IN ('GAMING', 'BARBER', 'CAFE', 'JUICE', 'TAILORING')) THEN
        RAISE EXCEPTION 'a business kit or a B33 category exists: 0015''s catalogue can''t hold it'
          USING ERRCODE = 'check_violation';
      END IF;
    END $$
"""

DOWNGRADE: Final = (
    "SET LOCAL lock_timeout = '2s'",
    "LOCK TABLE products IN ACCESS EXCLUSIVE MODE",
    _KITS_OR_NEW,
    "ALTER TABLE products DROP CONSTRAINT products_category_valid",
    _CATEGORY_CHECK.format(_in(OLD_CATEGORIES)),
    "ALTER TABLE products DROP COLUMN items, DROP COLUMN kind",  # their CHECKs go with them
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
