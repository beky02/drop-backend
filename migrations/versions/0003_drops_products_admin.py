"""B05: product display fields, drop time CHECKs, registration rewrite guard, admin idempotency keys.

Revision ID: 0003_drops_products_admin
Revises: 0002_auth_flags_tokens
Create Date: 2026-11-21

- `products` gets the contract's display fields (B03 follow-up; B05 plan D5): `images` (http(s) URLs, at
  most 10, no NULLs), `warranty`, `delivery_terms`, `reference_source`. `condition` is one of
  NEW/USED/REFURBISHED and `specs` is a flat object of strings (`Product.specs`).
- `drops`: `start_at` and `registration_opens_at` are millisecond-aligned (core compares and hashes in ms),
  and registration opens before the start (plan D4). Once published (status no longer DRAFT), a drop's terms
  never change: product, entry fee, ladder, phases, safety stop; and it never goes back to DRAFT (money
  review M1: PRD §4.2 "never changed after the first registration"). Times stay writable for the engine/tests;
  a reschedule is a new drop (plan D14).
- `registrations`: a BEFORE INSERT OR UPDATE guard. The key and `registered_at` never change; the entry fee
  and its ledger link are set once (0/NULL → a value) and never rewritten or cleared, and the link must point
  at an `ENTRY_FEE_DEBIT` of this user for this drop and amount (what `modules/invariants` checks nightly, now
  refused at write time), and the fee must be the drop's entry fee; a new row starts ACTIVE with no bids;
  `bids_used` and `spent_santim` never go down; a paid row becomes `REFUNDED` only once its entry fee has a
  refund, and `REFUNDED` is final. Raises `check_violation` (a caller bug, not a user error).
- `admin_idempotency_keys`: Idempotency-Key replay for `/admin/*` (plan D8). `idempotency_keys.user_id`
  references `users`, and admins aren't users. Append-only like `idempotency_keys`.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_drops_products_admin"
down_revision: str | None = "0002_auth_flags_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRODUCT_CONDITIONS = "'NEW','USED','REFURBISHED'"  # contract Product.condition

UPGRADE: tuple[str, ...] = (
    # ------------------------------------------------------------------ products
    r"""
    CREATE FUNCTION all_http_urls(urls text[]) RETURNS boolean
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog, pg_temp
    AS $$ SELECT coalesce(bool_and(u ~ '^https?://\S+$' AND length(u) <= 2048), true)
          FROM unnest(urls) AS u $$
    """,
    "ALTER TABLE products ADD COLUMN images text[] NOT NULL DEFAULT '{}'",
    "ALTER TABLE products ADD COLUMN warranty text CHECK (length(warranty) BETWEEN 1 AND 500)",
    "ALTER TABLE products ADD COLUMN delivery_terms text CHECK (length(delivery_terms) BETWEEN 1 AND 2000)",
    "ALTER TABLE products ADD COLUMN reference_source text "
    "CHECK (length(reference_source) BETWEEN 1 AND 500)",
    "ALTER TABLE products ADD CONSTRAINT products_images_valid CHECK ("
    "cardinality(images) <= 10 AND (cardinality(images) = 0 OR array_ndims(images) = 1) "
    "AND array_position(images, NULL) IS NULL AND public.all_http_urls(images))",
    "ALTER TABLE products ADD CONSTRAINT products_condition_valid "
    f"CHECK (condition IN ({PRODUCT_CONDITIONS}))",
    "ALTER TABLE products ADD CONSTRAINT products_specs_flat_strings CHECK (jsonb_typeof(specs) = 'object' "
    "AND NOT jsonb_path_exists(specs, '$.* ? (@.type() != \"string\")'))",
    # ------------------------------------------------------------------ drops
    "ALTER TABLE drops ADD CONSTRAINT drops_start_at_ms "
    "CHECK (start_at = date_trunc('milliseconds', start_at))",
    "ALTER TABLE drops ADD CONSTRAINT drops_registration_opens_at_ms "
    "CHECK (registration_opens_at = date_trunc('milliseconds', registration_opens_at))",
    "ALTER TABLE drops ADD CONSTRAINT drops_registration_before_start "
    "CHECK (registration_opens_at < start_at)",
    """
    CREATE FUNCTION guard_drop_terms() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF OLD.status <> 'DRAFT' AND (
           NEW.status = 'DRAFT' OR NEW.product_id <> OLD.product_id
           OR NEW.entry_fee_santim <> OLD.entry_fee_santim OR NEW.fee_ladder_santim <> OLD.fee_ladder_santim
           OR NEW.phases <> OLD.phases OR NEW.max_duration_s <> OLD.max_duration_s)
      THEN
        RAISE EXCEPTION 'a published drop keeps its terms (product, entry fee, ladder, phases, safety stop)'
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "REVOKE EXECUTE ON FUNCTION guard_drop_terms() FROM PUBLIC",
    "CREATE TRIGGER drops_terms_frozen BEFORE UPDATE ON drops FOR EACH ROW "
    "EXECUTE FUNCTION guard_drop_terms()",
    # ------------------------------------------------------------------ registrations
    """
    CREATE FUNCTION guard_registration_write() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF TG_OP = 'UPDATE' AND (
           NEW.drop_id <> OLD.drop_id OR NEW.user_id <> OLD.user_id OR NEW.registered_at <> OLD.registered_at
           OR (OLD.entry_ledger_entry_id IS NOT NULL
               AND NEW.entry_ledger_entry_id IS DISTINCT FROM OLD.entry_ledger_entry_id)
           OR (OLD.entry_fee_santim <> 0 AND NEW.entry_fee_santim <> OLD.entry_fee_santim)
           OR NEW.bids_used < OLD.bids_used OR NEW.spent_santim < OLD.spent_santim
           OR (OLD.status = 'REFUNDED' AND NEW.status <> 'REFUNDED'))
      THEN
        RAISE EXCEPTION 'registration rewrite refused (key, entry fee link, counters or final status)'
          USING ERRCODE = 'check_violation';
      END IF;
      IF TG_OP = 'INSERT' AND (NEW.status <> 'ACTIVE' OR NEW.bids_used <> 0 OR NEW.spent_santim <> 0) THEN
        RAISE EXCEPTION 'a new registration starts ACTIVE with no bids' USING ERRCODE = 'check_violation';
      END IF;
      IF TG_OP = 'UPDATE' AND OLD.status = 'ACTIVE' AND NEW.status = 'REFUNDED'
         AND NEW.entry_ledger_entry_id IS NOT NULL AND NOT EXISTS (
           SELECT 1 FROM public.ledger_entries r WHERE r.reverses_entry_id = NEW.entry_ledger_entry_id)
      THEN
        RAISE EXCEPTION 'a paid registration becomes REFUNDED only after its entry fee refund'
          USING ERRCODE = 'check_violation';
      END IF;
      -- only when the link is being set (an unpaid row on a paid drop is the join's first step)
      IF NEW.entry_ledger_entry_id IS NOT NULL
         AND (TG_OP = 'INSERT' OR OLD.entry_ledger_entry_id IS NULL)
         AND (NOT EXISTS (
                SELECT 1 FROM public.ledger_entries l
                WHERE l.id = NEW.entry_ledger_entry_id AND l.type = 'ENTRY_FEE_DEBIT'
                  AND l.user_id = NEW.user_id AND l.ref_type = 'REGISTRATION' AND l.ref_id = NEW.drop_id
                  AND l.amount_santim = -NEW.entry_fee_santim)
              OR NEW.entry_fee_santim IS DISTINCT FROM (
                SELECT d.entry_fee_santim FROM public.drops d WHERE d.id = NEW.drop_id))
      THEN
        RAISE EXCEPTION 'entry fee must be the drop''s, linked to this user''s ENTRY_FEE_DEBIT for it'
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "REVOKE EXECUTE ON FUNCTION guard_registration_write() FROM PUBLIC",
    "CREATE TRIGGER registrations_write_guard BEFORE INSERT OR UPDATE ON registrations FOR EACH ROW "
    "EXECUTE FUNCTION guard_registration_write()",
    # ------------------------------------------------------------------ admin idempotency
    """
    CREATE TABLE admin_idempotency_keys (
      admin_id uuid NOT NULL,                    -- the admin token's `sub` (no admins table: ADR-010)
      key text NOT NULL CHECK (length(key) BETWEEN 1 AND 200),
      request_hash bytea NOT NULL,
      response_json jsonb NOT NULL,
      status_code smallint NOT NULL CHECK (status_code BETWEEN 200 AND 599),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (admin_id, key)
    )
    """,
    "REVOKE ALL ON admin_idempotency_keys FROM PUBLIC",
    "GRANT SELECT ON admin_idempotency_keys TO drop_readonly",
    "GRANT SELECT, INSERT ON admin_idempotency_keys TO drop_app",
    "CREATE TRIGGER admin_idempotency_keys_append_only BEFORE UPDATE OR DELETE ON admin_idempotency_keys "
    "FOR EACH ROW EXECUTE FUNCTION forbid_mutation()",
    "CREATE TRIGGER admin_idempotency_keys_no_truncate BEFORE TRUNCATE ON admin_idempotency_keys "
    "FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation()",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS admin_idempotency_keys")
    op.execute("DROP TRIGGER IF EXISTS registrations_write_guard ON registrations")
    op.execute("DROP TRIGGER IF EXISTS drops_terms_frozen ON drops")
    op.execute("DROP FUNCTION IF EXISTS guard_drop_terms()")
    op.execute("DROP FUNCTION IF EXISTS guard_registration_write()")
    op.execute("ALTER TABLE drops DROP CONSTRAINT IF EXISTS drops_registration_before_start")
    op.execute("ALTER TABLE drops DROP CONSTRAINT IF EXISTS drops_registration_opens_at_ms")
    op.execute("ALTER TABLE drops DROP CONSTRAINT IF EXISTS drops_start_at_ms")
    op.execute("ALTER TABLE products DROP CONSTRAINT IF EXISTS products_specs_flat_strings")
    op.execute("ALTER TABLE products DROP CONSTRAINT IF EXISTS products_condition_valid")
    op.execute("ALTER TABLE products DROP CONSTRAINT IF EXISTS products_images_valid")
    for col in ("reference_source", "delivery_terms", "warranty", "images"):
        op.execute(f"ALTER TABLE products DROP COLUMN IF EXISTS {col}")
    op.execute("DROP FUNCTION IF EXISTS all_http_urls(text[])")
