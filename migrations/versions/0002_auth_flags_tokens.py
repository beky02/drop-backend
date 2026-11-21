"""B04: paid flags enforced in the database (ADR-009), auth sessions + refresh tokens, daily free-token key.

Revision ID: 0002_auth_flags_tokens
Revises: 0001_initial
Create Date: 2026-11-21

- ADR-009: `require_feature_flag(<key>)` BEFORE INSERT triggers. `ledger_entries` of type BID_DEBIT /
  ENTRY_FEE_DEBIT need PAID_BIDDING_ENABLED; new `topup_orders` need TOPUP_ENABLED. Refunds, reversals,
  returns, admin adjustments and TOPUP_CREDIT are never gated (users must always get money back, and an order
  paid while the flag was ON is still credited). Fails closed: a missing flag row counts as OFF. SQLSTATE
  `DRF01` is mapped to `FLAG_OFF` by the app (`app.shared.db.FLAG_OFF_SQLSTATE`).
- The ungated paths must not become a back door (B04 money review): a `TOPUP_CREDIT` needs a PAID
  `topup_orders` row of the same user and amount, at most once per order; a refund/reversal must give back
  exactly its debit (same user, mirrored amount, allowed type pairing); `wallets` change only alongside the
  ledger row that explains them; `topup_orders` can't be rewritten (immutable identity/amount, forward-only
  status, refunds never shrink). These raise `check_violation` (a caller bug, not a user error).
- `auth_sessions` (one per login = one refresh-token family) and `refresh_tokens` (sha256 of the token only).
- `free_tokens.grant_day`: the Addis day of a daily grant; unique per user, so the grant job is idempotent.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_auth_flags_tokens"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FLAG_OFF_SQLSTATE = "DRF01"  # keep in sync with app.shared.db.FLAG_OFF_SQLSTATE (pinned by a test)

UPGRADE: tuple[str, ...] = (
    # ------------------------------------------------------------------ ADR-009
    f"""
    CREATE FUNCTION require_feature_flag() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    DECLARE
      v_enabled boolean;
    BEGIN
      SELECT f.enabled INTO v_enabled FROM public.feature_flags f WHERE f.key = TG_ARGV[0];
      IF v_enabled IS DISTINCT FROM true THEN   -- missing row or NULL counts as OFF (fail closed)
        RAISE EXCEPTION 'feature flag % is off: % on % refused', TG_ARGV[0], TG_OP, TG_TABLE_NAME
          USING ERRCODE = '{FLAG_OFF_SQLSTATE}';
      END IF;
      RETURN NEW;
    END $$
    """,
    "REVOKE EXECUTE ON FUNCTION require_feature_flag() FROM PUBLIC",
    "CREATE TRIGGER ledger_entries_paid_flag BEFORE INSERT ON ledger_entries FOR EACH ROW "
    "WHEN (NEW.type IN ('BID_DEBIT','ENTRY_FEE_DEBIT')) "
    "EXECUTE FUNCTION require_feature_flag('PAID_BIDDING_ENABLED')",
    "CREATE TRIGGER topup_orders_topup_flag BEFORE INSERT ON topup_orders FOR EACH ROW "
    "EXECUTE FUNCTION require_feature_flag('TOPUP_ENABLED')",
    # ------------------------------------------------------------------ guards on the ungated paths
    """
    CREATE FUNCTION require_paid_topup_order() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM public.topup_orders o
        WHERE o.id = NEW.ref_id AND o.user_id = NEW.user_id
          AND o.amount_santim = NEW.amount_santim AND o.status = 'PAID'
      ) THEN
        RAISE EXCEPTION 'TOPUP_CREDIT needs a PAID topup order of this user and amount'
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER ledger_entries_topup_credit_link BEFORE INSERT ON ledger_entries FOR EACH ROW "
    "WHEN (NEW.type = 'TOPUP_CREDIT') EXECUTE FUNCTION require_paid_topup_order()",
    "CREATE UNIQUE INDEX ledger_entries_one_credit_per_order_uq ON ledger_entries (ref_id) "
    "WHERE type = 'TOPUP_CREDIT'",
    """
    CREATE FUNCTION require_mirrored_reversal() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    DECLARE
      v_user uuid;
      v_type text;
      v_amount bigint;
    BEGIN
      SELECT o.user_id, o.type, o.amount_santim INTO v_user, v_type, v_amount
        FROM public.ledger_entries o WHERE o.id = NEW.reverses_entry_id;
      -- the CASE is parenthesised: plpgsql ends an IF condition at the first bare THEN
      IF v_user IS NULL OR v_user <> NEW.user_id OR v_amount <> -NEW.amount_santim OR NOT (CASE NEW.type
           WHEN 'ENTRY_FEE_REFUND' THEN v_type = 'ENTRY_FEE_DEBIT'
           WHEN 'DROP_CANCEL_REFUND' THEN v_type = 'BID_DEBIT'
           WHEN 'DISPUTE_REFUND' THEN v_type IN ('BID_DEBIT', 'ENTRY_FEE_DEBIT')
           WHEN 'RETURN_REVERSAL' THEN v_type = 'RETURN_TO_TELEBIRR_DEBIT'
           ELSE false END)
      THEN
        RAISE EXCEPTION '% must give back exactly one debit of the same user', NEW.type
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER ledger_entries_mirrored_reversal BEFORE INSERT ON ledger_entries FOR EACH ROW "
    "WHEN (NEW.type IN ('ENTRY_FEE_REFUND','DROP_CANCEL_REFUND','DISPUTE_REFUND','RETURN_REVERSAL')) "
    "EXECUTE FUNCTION require_mirrored_reversal()",
    """
    CREATE FUNCTION require_wallet_ledger_row() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF TG_OP = 'INSERT' THEN
        IF NEW.balance_santim <> 0 OR NEW.version <> 0 THEN
          RAISE EXCEPTION 'a wallet starts at balance 0, version 0' USING ERRCODE = 'check_violation';
        END IF;
      ELSIF NEW.user_id <> OLD.user_id OR NEW.version <> OLD.version + 1 OR NOT EXISTS (
          SELECT 1 FROM public.ledger_entries e
          WHERE e.user_id = NEW.user_id AND e.wallet_version = NEW.version
            AND e.balance_after_santim = NEW.balance_santim
        ) THEN
        RAISE EXCEPTION 'a wallet changes only with the ledger row for its next version'
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER wallets_follow_ledger BEFORE INSERT OR UPDATE ON wallets FOR EACH ROW "
    "EXECUTE FUNCTION require_wallet_ledger_row()",
    """
    CREATE FUNCTION guard_topup_order_update() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NEW.id <> OLD.id OR NEW.user_id <> OLD.user_id OR NEW.amount_santim <> OLD.amount_santim
         OR NEW.created_at <> OLD.created_at
         OR NEW.refunded_santim < OLD.refunded_santim
         OR (OLD.status = 'PAID' AND NEW.status <> 'PAID')
         OR (OLD.status <> 'PENDING' AND NEW.status = 'PENDING')
         OR (OLD.telebirr_trade_no IS NOT NULL AND NEW.telebirr_trade_no IS DISTINCT FROM OLD.telebirr_trade_no)
         OR (OLD.paid_at IS NOT NULL AND NEW.paid_at IS DISTINCT FROM OLD.paid_at)
      THEN
        RAISE EXCEPTION 'topup order % may only move forward', OLD.id USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER topup_orders_forward_only BEFORE UPDATE ON topup_orders FOR EACH ROW "
    "EXECUTE FUNCTION guard_topup_order_update()",
    "REVOKE EXECUTE ON FUNCTION require_paid_topup_order() FROM PUBLIC",
    "REVOKE EXECUTE ON FUNCTION require_mirrored_reversal() FROM PUBLIC",
    "REVOKE EXECUTE ON FUNCTION require_wallet_ledger_row() FROM PUBLIC",
    "REVOKE EXECUTE ON FUNCTION guard_topup_order_update() FROM PUBLIC",
    # ------------------------------------------------------------------ auth
    """
    CREATE TABLE auth_sessions (
      id uuid PRIMARY KEY,                       -- the refresh-token family; `sid` claim of access tokens
      user_id uuid NOT NULL REFERENCES users,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      revoked_at timestamptz,
      revoke_reason text CHECK (revoke_reason IN ('REUSE_DETECTED','LOGOUT','ADMIN','USER_SUSPENDED')),
      CHECK ((revoked_at IS NULL) = (revoke_reason IS NULL))
    )
    """,
    "CREATE INDEX auth_sessions_user_idx ON auth_sessions (user_id)",
    """
    CREATE TABLE refresh_tokens (
      id uuid PRIMARY KEY,
      session_id uuid NOT NULL REFERENCES auth_sessions,
      token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),  -- sha256, never the token
      issued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      expires_at timestamptz NOT NULL,
      used_at timestamptz,                       -- set when rotated; a second presentation is reuse
      CHECK (expires_at > issued_at)
    )
    """,
    "CREATE INDEX refresh_tokens_session_idx ON refresh_tokens (session_id)",
    # ------------------------------------------------------------------ free tokens
    "ALTER TABLE free_tokens ADD COLUMN grant_day date",
    "CREATE UNIQUE INDEX free_tokens_daily_grant_uq ON free_tokens (user_id, grant_day) "
    "WHERE grant_day IS NOT NULL",
    # ------------------------------------------------------------------ grants
    "REVOKE ALL ON auth_sessions FROM PUBLIC",
    "REVOKE ALL ON refresh_tokens FROM PUBLIC",
    "GRANT SELECT ON auth_sessions, refresh_tokens TO drop_readonly",
    "GRANT SELECT, INSERT, UPDATE ON auth_sessions, refresh_tokens TO drop_app",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS free_tokens_daily_grant_uq")
    op.execute("ALTER TABLE free_tokens DROP COLUMN IF EXISTS grant_day")
    op.execute("DROP TABLE IF EXISTS refresh_tokens")
    op.execute("DROP TABLE IF EXISTS auth_sessions")
    op.execute("DROP TRIGGER IF EXISTS topup_orders_forward_only ON topup_orders")
    op.execute("DROP TRIGGER IF EXISTS wallets_follow_ledger ON wallets")
    op.execute("DROP TRIGGER IF EXISTS ledger_entries_mirrored_reversal ON ledger_entries")
    op.execute("DROP TRIGGER IF EXISTS ledger_entries_topup_credit_link ON ledger_entries")
    op.execute("DROP INDEX IF EXISTS ledger_entries_one_credit_per_order_uq")
    op.execute("DROP FUNCTION IF EXISTS guard_topup_order_update()")
    op.execute("DROP FUNCTION IF EXISTS require_wallet_ledger_row()")
    op.execute("DROP FUNCTION IF EXISTS require_mirrored_reversal()")
    op.execute("DROP FUNCTION IF EXISTS require_paid_topup_order()")
    op.execute("DROP TRIGGER IF EXISTS topup_orders_topup_flag ON topup_orders")
    op.execute("DROP TRIGGER IF EXISTS ledger_entries_paid_flag ON ledger_entries")
    op.execute("DROP FUNCTION IF EXISTS require_feature_flag()")
