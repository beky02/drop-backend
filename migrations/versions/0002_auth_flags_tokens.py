"""B04: paid flags enforced in the database (ADR-009), auth sessions + refresh tokens, daily free-token key.

Revision ID: 0002_auth_flags_tokens
Revises: 0001_initial
Create Date: 2026-11-21

- ADR-009: `require_feature_flag(<key>)` BEFORE INSERT triggers. `ledger_entries` of type BID_DEBIT /
  ENTRY_FEE_DEBIT need PAID_BIDDING_ENABLED; new `topup_orders` need TOPUP_ENABLED. Refunds, reversals,
  returns, admin adjustments and TOPUP_CREDIT are never gated (users must always get money back, and an order
  paid while the flag was ON is still credited). Fails closed: a missing flag row counts as OFF. SQLSTATE
  `DRF01` is mapped to `FLAG_OFF` by the app (`app.shared.db.FLAG_OFF_SQLSTATE`).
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
    op.execute("DROP TRIGGER IF EXISTS topup_orders_topup_flag ON topup_orders")
    op.execute("DROP TRIGGER IF EXISTS ledger_entries_paid_flag ON ledger_entries")
    op.execute("DROP FUNCTION IF EXISTS require_feature_flag()")
