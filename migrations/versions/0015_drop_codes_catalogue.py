"""B19a: drop codes and the catalogue fields (plan §3.2; contract 0.13.7).

Revision ID: 0015_drop_codes_catalogue
Revises: 0014_phone_login
Create Date: 2026-11-27

0001–0014 are committed, so they are never edited (CLAUDE.md).

- **`drops.code`:** `DR-` and 5 Crockford base32 characters (`app/core/drop_codes.py`), NOT NULL, UNIQUE,
  given by the database on insert (`DEFAULT drop_code()`), and never changed after it, DRAFT included (the
  contract: "unique and never changed"). `drop_code()` draws 25 bits of `gen_random_uuid()` (a CSPRNG,
  built in since PG 13) and draws again while the code is in use. A code isn't a secret (drop pages are
  public), but it isn't guessable from creation order either. Two inserts that draw the same unused code at
  once (about 1 in 33 million) → the unique index refuses the second (a 500; the admin create's retry with
  the same Idempotency-Key makes a new one). It gives up after `MAX_DRAWS` (32) codes in use (security review
  N4). Every existing drop gets one here, row by row, the same way.
- **`drops_code_frozen`:** `BEFORE UPDATE OF code`, like 0005's `drops_cancel_reason_frozen`: only an
  UPDATE that names `code` fires it, so the bid's, the engine's and the admin commands' updates never run it
  (0003's `guard_drop_terms`, which runs on every UPDATE, is left alone). The bid's UPDATE still pays a little
  (concurrency review MINOR 2): it changes `deadline_at`, which `drops_live_deadline_idx` covers, so it is
  never a HOT update and adds an entry to `drops_code_uq` too, and every UPDATE checks `drops_code_valid`. A
  few µs against the bid's 5 ms p95: `make perf AB=main` measures it (B19a report).
- **`products.category`:** PHONE | TV | APPLIANCE | AIRTIME | OTHER (`ProductCategory`), NOT NULL, `OTHER` for
  every existing product (the owner, 27 Nov 2026: D6).
- **`products.image_small` / `image_medium`:** request 012's two sizes, nullable, https only (the contract's
  pattern; `images` keeps 0003's http(s)), plain ASCII with a host (`HTTPS_URL`, security review N2), at most
  2,048 characters like `images`.
- Grants: `drop_app` executes `drop_code()` (a column DEFAULT runs as the inserting role); `PUBLIC` doesn't.
- `lock_timeout` 2 s, `drops` then `products` in ACCESS EXCLUSIVE mode, the order every drop read and publish
  takes them in (concurrency review MINOR 1: admin create locks its product FOR SHARE before inserting the
  drop, so a create at the moment of the deploy can deadlock with it; Postgres finds that within its 1 s
  `deadlock_timeout` and either side retries: the deploy, or the create with the same Idempotency-Key). Each
  lock wait is bounded on its own, so behind a long transaction the deploy fails (retry it) after at most 2 s
  on each table; bids queue behind its request for that long.
- **Never while a drop runs** (concurrency review MINOR 3): with both tables held, the migration refuses
  (55006 `object_in_use`) if any drop is LIVE or PAUSED. Every bid waits on `drops` while it runs, and a bid's
  time is the database clock after its lock (rule 2), so a bid sent before the deadline could be refused as
  late. Apply it between drops.
- Downgrade drops all of it.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from alembic import op

revision: str = "0015_drop_codes_catalogue"
down_revision: str | None = "0014_phone_login"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ALPHABET: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32 (= app.core.drop_codes.ALPHABET)
CODE_PATTERN: Final = "^DR-[0-9A-HJKMNP-TV-Z]{5}$"  # = contract DropSummary.code
CATEGORIES: Final = ("PHONE", "TV", "APPLIANCE", "AIRTIME", "OTHER")  # = contract ProductCategory
MAX_URL: Final = 2048


# An https URL of plain ASCII with a host (security review N2): no quotes, brackets, spaces, controls, bidi or
# zero-width characters, and no empty host, so the value is safe in CSS `url()` or an attribute too.
HTTPS_URL: Final = r"^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?/[A-Za-z0-9._~%/:@!$&*+,;=?-]*$"
MAX_DRAWS: Final = 32  # drop_code() gives up after this many codes in use (never near: 33.5 million exist)


def _https(col: str) -> str:
    return (
        f"ALTER TABLE products ADD CONSTRAINT products_{col}_https "
        f"CHECK ({col} ~ '{HTTPS_URL}' AND length({col}) <= {MAX_URL})"
    )


UPGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    "LOCK TABLE drops, products IN ACCESS EXCLUSIVE MODE",
    """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.drops WHERE status IN ('LIVE', 'PAUSED')) THEN
        RAISE EXCEPTION 'a drop is live or paused: apply 0015 between drops' USING ERRCODE = 'object_in_use';
      END IF;
    END $$
    """,
    # ------------------------------------------------------------------ products
    "ALTER TABLE products ADD COLUMN category text NOT NULL DEFAULT 'OTHER'",
    "ALTER TABLE products ADD CONSTRAINT products_category_valid CHECK (category IN ("
    + ",".join(f"'{c}'" for c in CATEGORIES)
    + "))",
    "ALTER TABLE products ADD COLUMN image_small text",
    "ALTER TABLE products ADD COLUMN image_medium text",
    _https("image_small"),
    _https("image_medium"),
    # ------------------------------------------------------------------ drops.code
    # the alphabet written out (no f-string in SQL); tests/unit/core/test_drop_codes.py checks it
    """
    CREATE FUNCTION drop_code() RETURNS text
    LANGUAGE plpgsql VOLATILE SET search_path = pg_catalog, pg_temp AS $$
    DECLARE
      alphabet constant text := '0123456789ABCDEFGHJKMNPQRSTVWXYZ';
      raw bytea;
      bits bigint;
      candidate text;
      draws int := 0;
    BEGIN
      LOOP
        draws := draws + 1;
        IF draws > 32 THEN  -- MAX_DRAWS: never spin holding the inserting transaction
          RAISE EXCEPTION 'no free drop code after 32 draws' USING ERRCODE = 'unique_violation';
        END IF;
        raw := uuid_send(gen_random_uuid());  -- bytes 0-3 of a version-4 UUID are all random
        bits := (get_byte(raw, 0)::bigint << 24) | (get_byte(raw, 1) << 16) | (get_byte(raw, 2) << 8)
                | get_byte(raw, 3);
        candidate := 'DR-';
        FOR i IN 0..4 LOOP
          candidate := candidate || substr(alphabet, ((bits >> (5 * i)) & 31)::int + 1, 1);
        END LOOP;
        EXIT WHEN NOT EXISTS (SELECT 1 FROM public.drops d WHERE d.code = candidate);
      END LOOP;
      RETURN candidate;
    END $$
    """,
    "REVOKE EXECUTE ON FUNCTION drop_code() FROM PUBLIC",
    "GRANT EXECUTE ON FUNCTION drop_code() TO drop_app",
    "ALTER TABLE drops ADD COLUMN code text",
    # the index first (NULLs never conflict): each draw's NOT EXISTS is an index probe, and the backfill is
    # unique as it goes (concurrency review NIT 4)
    "CREATE UNIQUE INDEX drops_code_uq ON drops (code)",
    # one row at a time, so each draw sees the codes already given (the backfill trips no guard: 0003's
    # compares the terms, 0005's are `UPDATE OF status` / `cancel_reason`)
    """
    DO $$
    DECLARE r record;
    BEGIN
      FOR r IN SELECT id FROM public.drops WHERE code IS NULL ORDER BY id LOOP
        UPDATE public.drops SET code = public.drop_code() WHERE id = r.id;
      END LOOP;
    END $$
    """,
    "ALTER TABLE drops ALTER COLUMN code SET DEFAULT public.drop_code()",
    "ALTER TABLE drops ALTER COLUMN code SET NOT NULL",
    f"ALTER TABLE drops ADD CONSTRAINT drops_code_valid CHECK (code ~ '{CODE_PATTERN}')",
    """
    CREATE FUNCTION forbid_drop_code_change() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      RAISE EXCEPTION 'a drop''s code never changes' USING ERRCODE = 'check_violation';
    END $$
    """,
    "REVOKE EXECUTE ON FUNCTION forbid_drop_code_change() FROM PUBLIC",
    "CREATE TRIGGER drops_code_frozen BEFORE UPDATE OF code ON drops FOR EACH ROW "
    "WHEN (NEW.code IS DISTINCT FROM OLD.code) EXECUTE FUNCTION forbid_drop_code_change()",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute("LOCK TABLE drops, products IN ACCESS EXCLUSIVE MODE")
    op.execute("DROP TRIGGER IF EXISTS drops_code_frozen ON drops")
    op.execute("DROP FUNCTION IF EXISTS forbid_drop_code_change()")
    op.execute("ALTER TABLE drops DROP COLUMN IF EXISTS code")  # its index, CHECK and DEFAULT go with it
    op.execute("DROP FUNCTION IF EXISTS drop_code()")
    for col in ("image_medium", "image_small", "category"):  # their CHECKs go with them
        op.execute(f"ALTER TABLE products DROP COLUMN IF EXISTS {col}")
