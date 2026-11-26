"""B18a: paid bids only (request 018, the owner's O36: no free bids, ever).

Revision ID: 0013_paid_bids_only
Revises: 0012_public_log_support
Create Date: 2026-11-26

0001–0012 are committed, so they are never edited (CLAUDE.md).

- **`FREE_TOKENS_ENABLED` is locked OFF** (B18a D1 = A, ADR-009 amendment): the row is set OFF (a dev or test
  database may hold it ON after `make flags-on`), then `feature_flags_free_tokens_locked` refuses `enabled` for
  that key: any UPDATE or upsert that turns it on fails, the migrator's too; lifting it is a schema change by the
  table's owner (a new migration), never a flag switch. The row stays, so 0004's
  `bids_free_token_flag` keeps refusing every `FREE_TOKEN` bid (ADR-009: fail closed).
- **The tokens already granted are voided** (D2 = A, 018 item 1): every unused, unvoided token gets
  `voided_reason = 'PAID_BIDS_ONLY'`. Used tokens and their bids keep their history; `bids` and `ledger_entries`
  are untouched.
- Downgrade drops the constraint only: the flag stays OFF and a voided token stays voided (a downgrade never
  hands tokens back).
- Order (B18a concurrency review): the void first, then the flag row (always stamped: `changed_at` says when it
  was locked), then the ALTER last, so its ACCESS EXCLUSIVE lock on `feature_flags` (which every paid-insert
  trigger reads) is held only for the 4-row check and the commit. `lock_timeout` 2 s on it: behind a long
  transaction that read the flags it fails (retry the deploy) rather than queue every bid behind it.
- Deploy the B18a code with or before this migration, and stop the old worker and engine first: old code could
  still grant (the hourly job) or give back (a cancel) a token after the void.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0013_paid_bids_only"
down_revision: str | None = "0012_public_log_support"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VOID_REASON = "PAID_BIDS_ONLY"

UPGRADE: tuple[str, ...] = (
    f"UPDATE free_tokens SET voided_reason = '{VOID_REASON}' WHERE used_at IS NULL AND voided_reason IS NULL",
    "UPDATE feature_flags SET enabled = false, clearance_ref = NULL, approved_by = NULL, "
    "changed_at = clock_timestamp() WHERE key = 'FREE_TOKENS_ENABLED'",
    "SET LOCAL lock_timeout = '2s'",
    "ALTER TABLE feature_flags ADD CONSTRAINT feature_flags_free_tokens_locked "
    "CHECK (key <> 'FREE_TOKENS_ENABLED' OR NOT enabled)",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("ALTER TABLE feature_flags DROP CONSTRAINT IF EXISTS feature_flags_free_tokens_locked")
