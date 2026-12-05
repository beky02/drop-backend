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
  a `name` of 1–120 characters with no control or line-break character (C0, DEL, C1, U+2028/9;
  `jsonb_path_exists`, as 0003's `products_specs_flat_strings`). The admin schema checks the rest, as for every
  product text (B29): no blanks at either end and no personal data or links.
- **`products_category_valid`** (0015) is dropped and added again with GAMING, BARBER, CAFE, JUICE and
  TAILORING (the contract's `ProductCategory`, plan D3); every old value stays.
- **Between drops** (as 0021–0024; concurrency review MINOR 1): `lock_timeout` 2 s; 55006 `object_in_use`
  while a drop is LIVE or PAUSED, checked unlocked first (refuse before queueing a lock), then again once
  `products` is held ACCESS EXCLUSIVE. While that lock waits (at most 2 s, then 55P03: retry) every new reader
  of `products` queues behind it (the gateway's snapshot and lobby reads, `_LIVE_VIEW`; the drop reads,
  `/winners`, results, claims, my drops, the notifier), and so do an admin's approval of a pause, resume,
  cancel or postpone and a publish, with their drop row held: bids, joins and the close on that drop would wait
  that long. Hence between drops (the staging pre-deploy's `drops_in_the_way` refuses otherwise too). The bid,
  the join and the close themselves never read `products`. One ALTER TABLE (the columns, the two CHECKs and the
  category swap), so the catalogue (hundreds of rows) is scanned once, in milliseconds, with no rewrite.
  `products` is in `tools/selection.py` `BID_TABLES` (B13d): the gate runs every perf test for it (owed,
  BACKLOG §3).
- **Deploy order** (concurrency review NIT 3): migrate first, then the code (B33's code reads `kind` and
  `items`: on 0024 every drop read, list, publish, admin approval answer and `/winners` would fail with 42703).
  To undo: roll the code back first, then downgrade. The code before B33 runs on 0025 unchanged (it never
  selects the new columns; its inserts take their defaults).
- Grants: table-level on `products` (0001), so the new columns need none.
- **Downgrade** refuses (55006) while a drop is LIVE or PAUSED, and (23514) while a KIT or a product of a new
  category exists (0015's CHECK would refuse the category and a kit would lose its items): both checked
  unlocked first (concurrency NIT 2: no queue behind a lock only to refuse), then under the lock. Otherwise it
  restores 0015's CHECK and drops the two columns.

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


# An element that isn't exactly {qty, name}: a whole-number qty 1–99 and a name of 1–120 characters with no
# control or line-break character (`_CONTROLS`). Strict mode, so a nested array isn't unwrapped; a
# key is found through `keyvalue()`, since in strict mode a missing key is an error and an error in a filter
# selects nothing (the first true term of the `||` wins before a later term can fail).
# The characters a name never holds: C0 (NUL can't be in jsonb), DEL, C1, U+2028/9. Each `\\uXXXX` is the jsonpath
# string's escaped backslash, so the regex itself reads `\uXXXX` (security review NIT 2)
_CONTROLS: Final = r"\\u0001-\\u001f\\u007f-\\u009f\\u2028\\u2029"
_BAD_ITEM: Final = (
    'strict $[*] ? (@.type() != "object" || !(exists(@.keyvalue() ? (@.key == "qty"))) '
    '|| !(exists(@.keyvalue() ? (@.key == "name"))) '
    '|| exists(@.keyvalue() ? (@.key != "qty" && @.key != "name")) '
    f'|| @.qty.type() != "number" || @.qty < 1 || @.qty > {ITEM_QTY_MAX} || @.qty.floor() != @.qty '
    f'|| @.name.type() != "string" || !(@.name like_regex "^[^{_CONTROLS}]{{1,{NAME_MAX}}}$"))'
)
_CATEGORY_CHECK: Final = "ADD CONSTRAINT products_category_valid CHECK (category IN ({}))"

# 0024's: no drop runs while `products` is held (the gateway's snapshot joins it)
_NO_DROP_RUNNING: Final = """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.drops WHERE status IN ('LIVE', 'PAUSED')) THEN
        RAISE EXCEPTION 'a drop is live or paused: apply or undo 0025 between drops' USING ERRCODE = 'object_in_use';
      END IF;
    END $$
"""


def _prologue(*checks: str) -> tuple[str, ...]:
    """Each check unlocked first (refuse before queueing a lock every reader of `products` waits on), then
    again under the ACCESS EXCLUSIVE lock the DDL takes anyway, taken up front (no lock upgrade)."""
    return (
        "SET LOCAL lock_timeout = '2s'",
        *checks,
        "LOCK TABLE products IN ACCESS EXCLUSIVE MODE",
        *checks,
    )


UPGRADE: Final = (
    *_prologue(_NO_DROP_RUNNING),
    # one statement: the columns, both CHECKs and the category swap in one pass (concurrency review NIT 1)
    "ALTER TABLE products ADD COLUMN kind text NOT NULL DEFAULT 'PRODUCT', "
    "ADD COLUMN items jsonb NOT NULL DEFAULT '[]'::jsonb, "
    f"ADD CONSTRAINT products_kind_valid CHECK (kind IN ({_in(KINDS)})), "
    "ADD CONSTRAINT products_items_valid CHECK (CASE "
    "WHEN jsonb_typeof(items) IS DISTINCT FROM 'array' THEN false "
    "WHEN kind = 'PRODUCT' THEN items = '[]'::jsonb "
    f"ELSE jsonb_array_length(items) BETWEEN {KIT_MIN_ITEMS} AND {KIT_MAX_ITEMS} "
    f"AND NOT jsonb_path_exists(items, '{_BAD_ITEM}') END), "
    "DROP CONSTRAINT products_category_valid, " + _CATEGORY_CHECK.format(_in(CATEGORIES)),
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
    *_prologue(_NO_DROP_RUNNING, _KITS_OR_NEW),
    "ALTER TABLE products DROP CONSTRAINT products_category_valid, "
    + _CATEGORY_CHECK.format(_in(OLD_CATEGORIES))
    + ", DROP COLUMN items, DROP COLUMN kind",  # their CHECKs go with them
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
