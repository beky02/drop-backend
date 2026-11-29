"""B21f: the drop's stored time floor (plan §1.1, §1.6; ADR-002's B21f amendment).

Revision ID: 0020_drop_time_floor
Revises: 0019_notifications_inbox
Create Date: 2026-11-29

0001–0019 are committed, so they are never edited (CLAUDE.md).

- **`drops.time_floor_at`** is the drop's time floor: the time of its latest start, bid, pause or resume. No
  later event of the drop is stamped before it (`core.clock.bid_now`).
  - The engine's start, every bid, pause and resume set it, in the UPDATE each one already runs.
  - Bids, pauses, resumes, cancels and live joins read it in their own drop lock statement. A `FOR UPDATE` that
    waited re-reads the row's newest version, so the floor is current (plan §1.1).
  - Before it, B15's floor was the last bid (or the start), which a resume doesn't move. After a clock step
    back that follows a resume, a bid or a pause could then be stamped before the resume (ADR-002, "Left").
  - NULL until the start. No index: only its own row reads it, under that row's lock.
- **Two named CHECKs.** `drops_time_floor_ms`: millisecond-aligned, as every clock column (0001: `core.clock.to_ms`
  is exact on read). `drops_time_floor_after_start`: never before `started_at`. Both pass on NULL.
- **No backfill.** The upgrade refuses while a drop runs, and the floor is read only while a drop runs, so every
  drop that ended before 0020 keeps NULL.
- **Never while a drop runs** (plan D5, as 0015 and 0016: B26a concurrency review MINOR 1):
  - `lock_timeout` 2 s, then `drops` in ACCESS EXCLUSIVE mode first. `ADD COLUMN` / `DROP COLUMN` need it, and
    while the lock waits behind a reader every bid's `FOR UPDATE` queues behind it.
  - Then 55006 `object_in_use` if any drop is LIVE or PAUSED. Apply it between drops, both ways.
- **Deploy order: migrate, then the code**, between drops, with no drop starting until the new code runs. Old code
  doesn't write the floor, so a drop it started or bid on would leave the floor behind its bids (concurrency
  review MINOR 1). A clock step back could then stamp a bid before an earlier one, and only the nightly
  `bid_hash_chain` would see it (time order).
  - Roll the code back or forward only between drops.
  - To undo 0020: roll the code back first (the new code selects the column), then downgrade, between drops.
- Grants: `drop_app` has table-level `SELECT, INSERT, UPDATE` on `drops` (0001). 0003's `drops_terms_frozen` and
  0005's guards name their own columns.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0020_drop_time_floor"
down_revision: str | None = "0019_notifications_inbox"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMN_NOTE = (  # no quote in it: it is spliced into the COMMENT's literal
    "B21f: the time floor of the drop, the time of its latest start, bid, pause or resume; no later event of "
    "the drop is stamped before it (core.clock.bid_now). NULL until the start"
)

_BETWEEN_DROPS = """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.drops WHERE status IN ('LIVE', 'PAUSED')) THEN
        RAISE EXCEPTION 'a drop is live or paused: apply 0020 between drops' USING ERRCODE = 'object_in_use';
      END IF;
    END $$
    """

UPGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    "LOCK TABLE drops IN ACCESS EXCLUSIVE MODE",
    _BETWEEN_DROPS,
    "ALTER TABLE drops ADD COLUMN time_floor_at timestamptz "
    "CONSTRAINT drops_time_floor_ms CHECK (time_floor_at = date_trunc('milliseconds', time_floor_at)), "
    "ADD CONSTRAINT drops_time_floor_after_start CHECK (time_floor_at >= started_at)",
    f"COMMENT ON COLUMN drops.time_floor_at IS '{COLUMN_NOTE}'",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


DOWNGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    "LOCK TABLE drops IN ACCESS EXCLUSIVE MODE",
    _BETWEEN_DROPS,
    "ALTER TABLE drops DROP COLUMN time_floor_at",  # its CHECKs and comment go with it
)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
