"""B09b: reconciliation's lease in its own column.

Revision ID: 0009_reconcile_lease
Revises: 0008_no_returns
Create Date: 2026-11-23

0006–0008 are committed, so they are never edited (CLAUDE.md).

- `topup_orders.check_lease_until`: while a query of this order is out, no other run claims it. It used to be
  written into `next_check_at`, so a failed query lost its place in the queue and a startup run's lease could
  outlive the next tick (B09 review-2 K2-4, K2-5). `next_check_at` is now only the order's place.
- `drop_readonly` may read it (it holds no payment data).
- The downgrade drops it: it is a schedule, not a record. Leases in flight then end with the column.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0009_reconcile_lease"
down_revision: str | None = "0008_no_returns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE: tuple[str, ...] = (
    "ALTER TABLE topup_orders ADD COLUMN check_lease_until timestamptz",
    "GRANT SELECT (check_lease_until) ON topup_orders TO drop_readonly",
)
DOWNGRADE: tuple[str, ...] = (
    "REVOKE SELECT (check_lease_until) ON topup_orders FROM drop_readonly",
    "ALTER TABLE topup_orders DROP COLUMN check_lease_until",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
