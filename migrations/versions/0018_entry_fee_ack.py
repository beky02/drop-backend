"""B20b: the entry-fee tick, acknowledged once per account (ADR-019 §2, ADR-003's amendment; plan D3, D4).

Revision ID: 0018_entry_fee_ack
Revises: 0017_claim_typed_name
Create Date: 2026-11-28

0001–0017 are committed, so they are never edited (CLAUDE.md).

- **`users.entry_fee_ack_at timestamptz NULL`**: when the account acknowledged that entry fees aren't
  refunded, written by the join that recorded it, at its time (= that registration's `registered_at`).
  Nullable without a default, so the ALTER changes the catalogue only (no table rewrite). Every existing
  account starts NULL (plan D4: no backfill, nothing is launched).
- **`guard_entry_fee_ack()`** (trigger `users_entry_fee_ack_guard`): once set, the time never changes and
  never goes back to NULL (a correction would be a new account fact, not an edit). Setting it from NULL is
  allowed. The trigger's `WHEN` keeps every other `users` update (logins, consent, preferences, renames) off
  plpgsql. Hardened as every guard since 0001: owned by `drop_migrator`, a fixed `search_path`, not SECURITY
  DEFINER, no EXECUTE for PUBLIC (so neither `drop_app` nor `drop_readonly` can call it).
- `lock_timeout` 2 s: the ALTER takes `users` in ACCESS EXCLUSIVE mode, which every join's, bid's and login's
  foreign-key check waits on; behind a long transaction the deploy fails fast (retry it) rather than queue
  them. Only `users` is locked (B16d concurrency-clock NIT 8): no `auth_sessions` lock is taken, so there is
  no order to get wrong against the revoke's and the telebirr login's `users` → `auth_sessions` (0014 locked
  the reverse).
- Downgrade drops the trigger, the function and the column (the ticks are lost: accounts are asked again).

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0018_entry_fee_ack"
down_revision: str | None = "0017_claim_typed_name"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GUARD = """
    CREATE FUNCTION guard_entry_fee_ack() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      RAISE EXCEPTION 'an entry-fee acknowledgement never changes once set'
        USING ERRCODE = 'check_violation';
    END $$
    """

UPGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    "ALTER TABLE users ADD COLUMN entry_fee_ack_at timestamptz",
    GUARD,
    "REVOKE EXECUTE ON FUNCTION guard_entry_fee_ack() FROM PUBLIC",
    "CREATE TRIGGER users_entry_fee_ack_guard BEFORE UPDATE ON users FOR EACH ROW "
    "WHEN (OLD.entry_fee_ack_at IS NOT NULL AND NEW.entry_fee_ack_at IS DISTINCT FROM OLD.entry_fee_ack_at) "
    "EXECUTE FUNCTION guard_entry_fee_ack()",
)

DOWNGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    "DROP TRIGGER IF EXISTS users_entry_fee_ack_guard ON users",
    "DROP FUNCTION IF EXISTS guard_entry_fee_ack()",
    "ALTER TABLE users DROP COLUMN IF EXISTS entry_fee_ack_at",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
