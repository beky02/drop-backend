"""B36: rich prize content on `products` (contract 0.13.45; plan D3, D4, D10).

Revision ID: 0028_product_content
Revises: 0027_keys_unread
Create Date: 2026-12-07

0001–0027 are committed, so they are never edited (CLAUDE.md).

- **`products.description text`** NULL: 1–600 characters, no control character but `\\n` (C0 but LF, DEL, C1,
  U+2028/9), at most 3 line breaks. The admin schema checks the rest (no blanks at either end, no personal
  data or links), as for every product text (B29).
- **`products.key_facts`, `highlights`, `business_ideas` jsonb NOT NULL DEFAULT `'[]'`**, each with a CHECK
  (one `CASE`, so `jsonb_array_length` never sees a non-array, as 0025): key facts 0–4 exactly `{value,
  label}` of 1–12 and 1–28 characters; highlights 0–4 exactly `{title, line}` of 1–40 and 1–120, and `[]` for
  a KIT; business ideas 0–3 strings of 1–100, and `[]` for a PRODUCT. No control or line-break character in
  any of them.
- **`products.images_small text[] NOT NULL DEFAULT '{}'`**: empty, or exactly as long as `images` with its
  first entry `image_small` (contract-keeper MINOR 3: then `image_small` is set), every entry 0015's
  `HTTPS_URL` of at most 2048 characters (`all_https_image_urls`, a helper: a CHECK can't run a subquery). An
  old product (`image_small` and no list) passes: the list is empty.
- **`products.spec_order text[]`** NULL (plan D3): the admin's key order of `specs`, which jsonb doesn't keep
  (it sorts keys by length, then bytes). NULL = a product made before 0028 (served in jsonb's order).
  Otherwise exactly the keys of `specs`, each once (`spec_keys_match`).
- **`products_items_valid`** is dropped and added again: a kit item may also hold `note` (a string of 1–80, no
  control or line-break character), `valueSantim` (a whole number 0–1 000 000 000) and `imageSmall` (a string;
  `kit_item_images` + `all_https_image_urls` hold it to the URL rule). A key that is present holds a value
  (the app leaves an absent one out, never null). `products_item_values_all_or_none`: every item has
  `valueSantim` or none does. `products_item_values_sum` (contract-keeper NIT 4): when they do, they add up to
  `reference_price_santim`, which is then set (`kit_item_value_sum`, a helper: jsonpath has no sum).
- **Between drops**, as 0025 (and for its reasons: every drop read, the gateway's snapshot and lobby,
  `/winners`, results, claims, my drops and the notifier join `products`; an approval's or a publish's drop
  row waits behind the queued lock): `lock_timeout` 2 s; 55006 `object_in_use` while a drop is LIVE or PAUSED,
  checked unlocked first, then under the ACCESS EXCLUSIVE lock taken up front. One ALTER TABLE: constant
  defaults (no rewrite) and the CHECKs scan the catalogue (hundreds of rows) once. `products` is in
  `tools/selection.py` `BID_TABLES` (B13d): every perf test, owed (BACKLOG §3).
- **Deploy order:** migrate first, then the code (B36's code selects the new columns: on 0027 the drop reads
  and the admin catalogue would fail with 42703). To undo: roll the code back first, then downgrade. The code
  before B36 runs on 0028 unchanged (it never selects the new columns; its inserts take their defaults, and
  items as it writes them pass the wider CHECK).
- Grants: table-level on `products` (0001), so the new columns need none. The helpers are IMMUTABLE SQL with a
  fixed `search_path` (as 0003's `all_http_urls`), executable by PUBLIC (they read only their arguments),
  created and dropped as `public.…` (security N2: never in whatever schema leads the migrator's search path),
  before the lock (concurrency NIT 1: the lock is held only for the ALTER).
- **Downgrade** refuses (55006) while a drop is LIVE or PAUSED, and (23514) while any product holds B36
  content (a description, a key fact, a highlight, a business idea, a small-image list, or a kit item with a
  new key): both checked unlocked first, then under the lock. A `spec_order` alone doesn't refuse: dropping it
  loses only the display order, never content. Otherwise it restores 0025's items CHECK and drops the columns
  and helpers. A refused upgrade or downgrade rolls back whole (the helpers too).

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from alembic import op

revision: str = "0028_product_content"
down_revision: str | None = "0027_keys_unread"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DESCRIPTION_MAX: Final = 600
DESCRIPTION_BREAKS_MAX: Final = 3
KEY_FACTS_MAX: Final = 4
FACT_VALUE_MAX: Final = 12
FACT_LABEL_MAX: Final = 28
HIGHLIGHTS_MAX: Final = 4
HIGHLIGHT_TITLE_MAX: Final = 40
HIGHLIGHT_LINE_MAX: Final = 120
IDEAS_MAX: Final = 3
IDEA_MAX: Final = 100
NOTE_MAX: Final = 80
VALUE_MAX: Final = 1_000_000_000  # the product price bound (admin schema `MAX_SANTIM`)
# 0025's (a kit item)
KIT_MIN_ITEMS: Final = 2
KIT_MAX_ITEMS: Final = 12
ITEM_QTY_MAX: Final = 99
NAME_MAX: Final = 120
# 0015's `HTTPS_URL` and bound (= contract `ProductImageUrl`)
HTTPS_URL: Final = r"^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?/[A-Za-z0-9._~%/:@!$&*+,;=?-]*$"
MAX_URL: Final = 2048

# 0025's characters a one-line text never holds (C0, DEL, C1, U+2028/9), as a jsonpath string's escaped backslashes
_CONTROLS: Final = r"\\u0001-\\u001f\\u007f-\\u009f\\u2028\\u2029"
# A description's (a plain SQL regex, so single backslashes): the same but LF
_DESCRIPTION_CONTROLS: Final = r"[\u0001-\u0009\u000b-\u001f\u007f-\u009f\u2028\u2029]"


def _line(path: str, most: int) -> str:
    """A jsonpath term true when `path` isn't a one-line string of 1–`most` characters."""
    return f'{path}.type() != "string" || !({path} like_regex "^[^{_CONTROLS}]{{1,{most}}}$")'


def _has(key: str) -> str:
    return f'exists(@.keyvalue() ? (@.key == "{key}"))'


def _exact(*keys: str) -> str:
    """Terms true for an element that isn't an object of exactly `keys` (0025's pattern: in strict mode the first
    true term of the `||` wins before a later term can fail on a missing key)."""
    others = " && ".join(f'@.key != "{k}"' for k in keys)
    missing = " || ".join(f"!({_has(k)})" for k in keys)
    return f'@.type() != "object" || {missing} || exists(@.keyvalue() ? ({others}))'


_BAD_FACT: Final = (
    f"strict $[*] ? ({_exact('value', 'label')} || {_line('@.value', FACT_VALUE_MAX)} "
    f"|| {_line('@.label', FACT_LABEL_MAX)})"
)
_BAD_HIGHLIGHT: Final = (
    f"strict $[*] ? ({_exact('title', 'line')} || {_line('@.title', HIGHLIGHT_TITLE_MAX)} "
    f"|| {_line('@.line', HIGHLIGHT_LINE_MAX)})"
)
_BAD_IDEA: Final = f"strict $[*] ? ({_line('@', IDEA_MAX)})"

# 0025's `_BAD_ITEM` widened: `qty` and `name` required, `note` / `valueSantim` / `imageSmall` optional (a present
# key holds a value), nothing else. A missing optional key is tested through `_has` before its value is read.
_ITEM_KEYS: Final = ("qty", "name", "note", "valueSantim", "imageSmall")
_BAD_ITEM: Final = (
    'strict $[*] ? (@.type() != "object" '
    f"|| !({_has('qty')}) || !({_has('name')}) "
    "|| exists(@.keyvalue() ? (" + " && ".join(f'@.key != "{k}"' for k in _ITEM_KEYS) + ")) "
    f'|| @.qty.type() != "number" || @.qty < 1 || @.qty > {ITEM_QTY_MAX} || @.qty.floor() != @.qty '
    f'|| @.name.type() != "string" || !(@.name like_regex "^[^{_CONTROLS}]{{1,{NAME_MAX}}}$") '
    f"|| ({_has('note')} && ({_line('@.note', NOTE_MAX)})) "
    f'|| ({_has("valueSantim")} && (@.valueSantim.type() != "number" || @.valueSantim < 0 '
    f"|| @.valueSantim > {VALUE_MAX} || @.valueSantim.floor() != @.valueSantim)) "
    f'|| ({_has("imageSmall")} && @.imageSmall.type() != "string"))'
)
# 0025's, unchanged (the downgrade restores it)
_OLD_BAD_ITEM: Final = (
    'strict $[*] ? (@.type() != "object" || !(exists(@.keyvalue() ? (@.key == "qty"))) '
    '|| !(exists(@.keyvalue() ? (@.key == "name"))) '
    '|| exists(@.keyvalue() ? (@.key != "qty" && @.key != "name")) '
    f'|| @.qty.type() != "number" || @.qty < 1 || @.qty > {ITEM_QTY_MAX} || @.qty.floor() != @.qty '
    f'|| @.name.type() != "string" || !(@.name like_regex "^[^{_CONTROLS}]{{1,{NAME_MAX}}}$"))'
)
_VALUED: Final = "lax $[*] ? (exists(@.valueSantim))"
_UNVALUED: Final = "lax $[*] ? (!(exists(@.valueSantim)))"


def _items_check(bad_item: str) -> str:
    return (
        "ADD CONSTRAINT products_items_valid CHECK (CASE "
        "WHEN jsonb_typeof(items) IS DISTINCT FROM 'array' THEN false "
        "WHEN kind = 'PRODUCT' THEN items = '[]'::jsonb "
        f"ELSE jsonb_array_length(items) BETWEEN {KIT_MIN_ITEMS} AND {KIT_MAX_ITEMS} "
        f"AND NOT jsonb_path_exists(items, '{bad_item}') END)"
    )


def _array_check(name: str, col: str, most: int, bad: str, *, empty_for: str | None) -> str:
    kind = f"WHEN kind = '{empty_for}' THEN {col} = '[]'::jsonb " if empty_for else ""
    return (
        f"ADD CONSTRAINT {name} CHECK (CASE WHEN jsonb_typeof({col}) IS DISTINCT FROM 'array' THEN false "
        f"{kind}ELSE jsonb_array_length({col}) <= {most} AND NOT jsonb_path_exists({col}, '{bad}') END)"
    )


_HELPERS: Final = (
    rf"""
    CREATE FUNCTION public.all_https_image_urls(urls text[]) RETURNS boolean
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog, pg_temp
    AS $$ SELECT coalesce(bool_and(u ~ '{HTTPS_URL}' AND length(u) <= {MAX_URL}), true)
          FROM unnest(urls) AS u $$
    """,
    # A kit's item pictures (the elements that are objects with an `imageSmall` string; the items CHECK refuses
    # every other shape). A non-array reads as none (its own CHECK refuses it).
    """
    CREATE FUNCTION public.kit_item_images(items jsonb) RETURNS text[]
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog, pg_temp
    AS $$ SELECT coalesce(array_agg(e ->> 'imageSmall'), '{}')
          FROM jsonb_array_elements(CASE WHEN jsonb_typeof(items) = 'array' THEN items ELSE '[]' END) AS e
          WHERE jsonb_typeof(e) = 'object' AND jsonb_typeof(e -> 'imageSmall') = 'string' $$
    """,
    # `keys` is exactly the keys of the object `specs`, each once (any order). A non-object never matches.
    """
    CREATE FUNCTION public.spec_keys_match(specs jsonb, keys text[]) RETURNS boolean
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog, pg_temp
    AS $$ SELECT CASE WHEN jsonb_typeof(specs) IS DISTINCT FROM 'object' THEN false
                      WHEN cardinality(keys) = 0 THEN specs = '{}'::jsonb
                      ELSE array_ndims(keys) = 1 AND array_position(keys, NULL) IS NULL
                           AND specs ?& keys
                           AND cardinality(keys) = (SELECT count(*) FROM jsonb_object_keys(specs))
                           AND cardinality(keys) = (SELECT count(DISTINCT k) FROM unnest(keys) AS k) END $$
    """,
    # The sum of a kit's item values (the items that are objects with a `valueSantim` number; the items CHECK
    # holds each to a whole number 0–1e9). NULL when none has one, or for a non-array (its own CHECK refuses it).
    """
    CREATE FUNCTION public.kit_item_value_sum(items jsonb) RETURNS numeric
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog, pg_temp
    AS $$ SELECT sum((e ->> 'valueSantim')::numeric)
          FROM jsonb_array_elements(CASE WHEN jsonb_typeof(items) = 'array' THEN items ELSE '[]' END) AS e
          WHERE jsonb_typeof(e) = 'object' AND jsonb_typeof(e -> 'valueSantim') = 'number' $$
    """,
)

# 0025's: no drop runs while `products` is held (the gateway's snapshot joins it)
_NO_DROP_RUNNING: Final = """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.drops WHERE status IN ('LIVE', 'PAUSED')) THEN
        RAISE EXCEPTION 'a drop is live or paused: apply or undo 0028 between drops' USING ERRCODE = 'object_in_use';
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
    *_HELPERS,  # before the lock: it is held for the ALTER only
    *_prologue(_NO_DROP_RUNNING),
    # one statement: the columns and every CHECK in one pass over the catalogue
    "ALTER TABLE products ADD COLUMN description text, "
    "ADD COLUMN key_facts jsonb NOT NULL DEFAULT '[]'::jsonb, "
    "ADD COLUMN highlights jsonb NOT NULL DEFAULT '[]'::jsonb, "
    "ADD COLUMN business_ideas jsonb NOT NULL DEFAULT '[]'::jsonb, "
    "ADD COLUMN images_small text[] NOT NULL DEFAULT '{}', "
    "ADD COLUMN spec_order text[], "
    f"ADD CONSTRAINT products_description_valid CHECK (char_length(description) BETWEEN 1 AND {DESCRIPTION_MAX} "
    f"AND description !~ '{_DESCRIPTION_CONTROLS}' "
    f"AND char_length(description) - char_length(replace(description, E'\\n', '')) <= {DESCRIPTION_BREAKS_MAX}), "
    + _array_check("products_key_facts_valid", "key_facts", KEY_FACTS_MAX, _BAD_FACT, empty_for=None)
    + ", "
    + _array_check("products_highlights_valid", "highlights", HIGHLIGHTS_MAX, _BAD_HIGHLIGHT, empty_for="KIT")
    + ", "
    + _array_check(
        "products_business_ideas_valid", "business_ideas", IDEAS_MAX, _BAD_IDEA, empty_for="PRODUCT"
    )
    + ", "
    "ADD CONSTRAINT products_images_small_valid CHECK ("
    "cardinality(images_small) IN (0, cardinality(images)) "
    "AND (cardinality(images_small) = 0 OR array_ndims(images_small) = 1) "
    "AND array_position(images_small, NULL) IS NULL AND public.all_https_image_urls(images_small) "
    "AND (cardinality(images_small) = 0 OR images_small[1] IS NOT DISTINCT FROM image_small)), "
    "ADD CONSTRAINT products_spec_order_valid CHECK (public.spec_keys_match(specs, spec_order)), "
    "DROP CONSTRAINT products_items_valid, "
    + _items_check(_BAD_ITEM)
    + ", ADD CONSTRAINT products_item_values_all_or_none CHECK (jsonb_typeof(items) IS DISTINCT FROM 'array' "
    f"OR NOT (jsonb_path_exists(items, '{_VALUED}') AND jsonb_path_exists(items, '{_UNVALUED}'))), "
    "ADD CONSTRAINT products_item_values_sum CHECK (public.kit_item_value_sum(items) IS NULL "
    "OR public.kit_item_value_sum(items) IS NOT DISTINCT FROM reference_price_santim), "
    "ADD CONSTRAINT products_item_images_valid CHECK (public.all_https_image_urls(public.kit_item_images(items)))",
    "COMMENT ON COLUMN products.description IS 'B36: About the prize (up to 3 line breaks)'",
    "COMMENT ON COLUMN products.key_facts IS 'B36: [{value, label}] 0-4, the drop page tiles'",
    "COMMENT ON COLUMN products.highlights IS 'B36: [{title, line}] 0-4, PRODUCT only'",
    "COMMENT ON COLUMN products.business_ideas IS 'B36: [text] 0-3, KIT only'",
    "COMMENT ON COLUMN products.images_small IS 'B36: every image 160 px, none or as many as images'",
    "COMMENT ON COLUMN products.spec_order IS 'B36: the admin''s key order of specs; NULL before 0028'",
)

# The refusal's test, written out (fixed SQL): a product with B36 content
_CONTENT_EXISTS: Final = """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.products WHERE description IS NOT NULL OR key_facts <> '[]'::jsonb
                 OR highlights <> '[]'::jsonb OR business_ideas <> '[]'::jsonb OR images_small <> '{}'
                 OR jsonb_path_exists(items,
                    'lax $[*] ? (exists(@.note) || exists(@.valueSantim) || exists(@.imageSmall))')) THEN
        RAISE EXCEPTION 'a product holds B36 content: 0027''s catalogue can''t hold it'
          USING ERRCODE = 'check_violation';
      END IF;
    END $$
"""

DOWNGRADE: Final = (
    *_prologue(_NO_DROP_RUNNING, _CONTENT_EXISTS),
    "ALTER TABLE products DROP CONSTRAINT products_item_images_valid, DROP CONSTRAINT products_item_values_sum, "
    "DROP CONSTRAINT products_item_values_all_or_none, DROP CONSTRAINT products_items_valid, "
    + _items_check(_OLD_BAD_ITEM)
    + ", DROP COLUMN spec_order, DROP COLUMN images_small, DROP COLUMN business_ideas, "
    "DROP COLUMN highlights, DROP COLUMN key_facts, DROP COLUMN description",  # their CHECKs go with them
    "DROP FUNCTION public.kit_item_value_sum(jsonb)",
    "DROP FUNCTION public.spec_keys_match(jsonb, text[])",
    "DROP FUNCTION public.kit_item_images(jsonb)",
    "DROP FUNCTION public.all_https_image_urls(text[])",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
