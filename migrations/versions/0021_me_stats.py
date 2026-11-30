"""B22e: `registrations` by user, Home's checklist switch and `sms_reminders`' new default (plan P2–P4).

Revision ID: 0021_me_stats
Revises: 0020_drop_time_floor
Create Date: 2026-11-30

0001–0020 are committed, so they are never edited (CLAUDE.md).

- **`registrations_user_drop_idx` on `registrations (user_id, drop_id)`**: `GET /me/drops` (both tabs) and
  `Me.stats` / `Me.onboarding` read the caller's registrations by user. The key is `(drop_id, user_id)`, and
  Postgres has no skip scan, so without this index every read scans the whole table (B22b plan D8,
  security-privacy MINOR-1: a launch blocker).
  - **Built `CONCURRENTLY`, first, in an autocommit block** (Alembic's `autocommit_block`; env.py runs one
    transaction per migration, as Alembic advises for this). A plain `CREATE INDEX` holds the table in SHARE
    mode for the whole build, which stops every join's INSERT, every bid's UPDATE of `bids_used` /
    `spent_santim` and every refund, and queues them behind it while it waits. `CONCURRENTLY` takes SHARE
    UPDATE EXCLUSIVE, which none of them conflicts with.
  - **No `lock_timeout` on it.** Its waits are for transactions already running, and it blocks nobody
    meanwhile. A timeout would only leave it half built.
  - **Re-run plan.** A failed or cancelled build leaves an INVALID index. The build is preceded by `DROP INDEX
    CONCURRENTLY IF EXISTS`, and the version stays 0020 until the whole migration commits, so running `alembic
    upgrade` again drops the invalid index and builds it again. A failure in the `users` part (below) leaves
    the built index and version 0020: the re-run rebuilds it the same way.
  - The bid's UPDATEs stay HOT (`user_id` and `drop_id` never change). The join's INSERT and the leave's
    DELETE write one more index entry (`make perf AB=main` measures it: B13d).
- **`users.home_checklist_hidden boolean NOT NULL DEFAULT false`**: the user closed Home's "Get started"
  checklist (`Preferences.homeChecklistHidden`). A constant default changes the catalogue only (no rewrite).
  No new grant: `users` has table-level grants (0001: `drop_app` SELECT, INSERT, UPDATE; `drop_readonly`
  SELECT).
- **`users.sms_reminders` defaults to `true`** (O14): an account not made by sign-up (the telebirr login's
  `insert_user`) starts with SMS on; sign-up sets it from its switch. **No backfill** (the owner's D1, 30 Nov
  2026): every existing account keeps its value.
- The `users` part runs in the migration's own transaction, after the build, with `lock_timeout` 2 s (as
  0018): its one ALTER takes `users` in ACCESS EXCLUSIVE mode for milliseconds, which every join's, bid's and
  login's foreign-key check waits on. Behind a long transaction it fails fast (retry it) rather than queue
  them. No transaction holds `registrations` and `users` together.
- **Between drops** (as 0015, 0016 and 0020), both ways: 55006 `object_in_use` while a drop is LIVE or PAUSED,
  checked before the build and again before the ALTER. The check takes no lock (locking `drops` would stall
  what the build avoids), so a drop going LIVE between the check and the ALTER isn't caught; the ALTER's 2 s
  timeout bounds its bids' wait then.
- **Deploy order: migrate, then the code** (the new code reads the column). Old code runs on the new schema.
  To undo 0021: roll the code back first, then downgrade, between drops.

Runs as `drop_migrator` (the table owner: `CONCURRENTLY` needs it); statements one by one (asyncpg prepares
each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0021_me_stats"
down_revision: str | None = "0020_drop_time_floor"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX = "registrations_user_drop_idx"
COLUMN_NOTE = (  # no quote in it: it is spliced into the COMMENT's literal
    "B22e: the user closed the Get started checklist of Home (Preferences.homeChecklistHidden)"
)

_BETWEEN_DROPS = """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.drops WHERE status IN ('LIVE', 'PAUSED')) THEN
        RAISE EXCEPTION 'a drop is live or paused: apply 0021 between drops' USING ERRCODE = 'object_in_use';
      END IF;
    END $$
    """

BUILD: tuple[str, ...] = (  # in autocommit: CONCURRENTLY can't run in a transaction
    _BETWEEN_DROPS,
    f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}",  # an INVALID one left by a failed build (the re-run plan)
    f"CREATE INDEX CONCURRENTLY {INDEX} ON registrations (user_id, drop_id)",
)
USERS_UP: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    _BETWEEN_DROPS,
    "ALTER TABLE users ADD COLUMN home_checklist_hidden boolean NOT NULL DEFAULT false, "
    "ALTER COLUMN sms_reminders SET DEFAULT true",
    f"COMMENT ON COLUMN users.home_checklist_hidden IS '{COLUMN_NOTE}'",
)


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for stmt in BUILD:
            op.execute(stmt)
    for stmt in USERS_UP:
        op.execute(stmt)


UNBUILD: tuple[str, ...] = (_BETWEEN_DROPS, f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX}")
USERS_DOWN: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    _BETWEEN_DROPS,
    "ALTER TABLE users DROP COLUMN IF EXISTS home_checklist_hidden, "
    "ALTER COLUMN sms_reminders SET DEFAULT false",
)


def downgrade() -> None:
    """The index first (idempotent, in autocommit), then the `users` part in the migration's transaction: a
    failure in it leaves version 0021 and no index, and the re-run passes the index step and tries again."""
    with op.get_context().autocommit_block():
        for stmt in UNBUILD:
            op.execute(stmt)
    for stmt in USERS_DOWN:
        op.execute(stmt)
