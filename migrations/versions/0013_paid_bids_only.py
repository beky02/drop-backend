"""B18a: paid bids only (request 018, the owner's O36: no free bids, ever).

Revision ID: 0013_paid_bids_only
Revises: 0012_public_log_support
Create Date: 2026-11-26

0001–0012 are committed, so they are never edited (CLAUDE.md).

- **`FREE_TOKENS_ENABLED` is locked OFF** (B18a D1 = A, ADR-009 amendment): the row is set OFF (a dev or test
  database may hold it ON after `make flags-on`), then `feature_flags_free_tokens_locked` refuses `enabled` for
  that key, so not even the migrator can turn it on without a new migration. The row stays, so 0004's
  `bids_free_token_flag` keeps refusing every `FREE_TOKEN` bid (ADR-009: fail closed).
- **The tokens already granted are voided** (D2 = A, 018 item 1): every unused, unvoided token gets
  `voided_reason = 'PAID_BIDS_ONLY'`. Used tokens and their bids keep their history; `bids` and `ledger_entries`
  are untouched.
- Downgrade drops the constraint only: the flag stays OFF and a voided token stays voided (a downgrade never
  hands tokens back).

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
    "UPDATE feature_flags SET enabled = false, clearance_ref = NULL, changed_at = clock_timestamp() "
    "WHERE key = 'FREE_TOKENS_ENABLED' AND enabled",
    "ALTER TABLE feature_flags ADD CONSTRAINT feature_flags_free_tokens_locked "
    "CHECK (key <> 'FREE_TOKENS_ENABLED' OR NOT enabled)",
    f"UPDATE free_tokens SET voided_reason = '{VOID_REASON}' WHERE used_at IS NULL AND voided_reason IS NULL",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("ALTER TABLE feature_flags DROP CONSTRAINT IF EXISTS feature_flags_free_tokens_locked")
