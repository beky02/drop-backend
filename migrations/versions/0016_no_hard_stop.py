"""B26a: no hard stop (ADR-020, O4; plan §4). The owner, 27 Nov 2026: "Yes A" (the CHECK dropped, no replacement).

Revision ID: 0016_no_hard_stop
Revises: 0015_drop_codes_catalogue
Create Date: 2026-11-27

0001–0015 are committed, so they are never edited (CLAUDE.md).

- **0001's hard-stop CHECK on `drops` goes** (`deadline_at <= started_at + max_duration_s + paused_total_ms`,
  "the safety stop always wins"): a drop has no maximum length and no safety stop (O4), so a deadline past
  `started_at + max_duration_s` is a normal deadline now. 0001 left it unnamed, so Postgres named it
  (`drops_check<n>`): the `DO` block finds it by its definition (the only CHECK on `drops` naming both
  `max_duration_s` and `deadline_at`), refuses unless exactly one matches, and drops it.
- **No replacement guard** (the owner, plan §6.1 Q2 = A): the code and `core.clock` keep "a deadline never moves
  earlier" (properties, golden, B06's soak); pause and cancel (two admins) and B12a's drop-length alert are the
  mitigations. B12c's optional "`deadline_at` never decreases" trigger stays optional there.
- **`drops.max_duration_s` stays** `NOT NULL DEFAULT 10800 CHECK (> 0)`: admin create still takes and stores it
  until B26b, and the views read it; nothing enforces it any more. A column comment says so. 0003's
  `guard_drop_terms` (`<>`) stays right: the column is never NULL.
- No refusal while a drop is LIVE: dropping a CHECK is a catalogue change (a brief ACCESS EXCLUSIVE lock on
  `drops`, bounded by the 2 s `lock_timeout`; bids queue behind it for at most that long), and the old code
  still clamps at the stop, so it runs against the new schema too. **Deploy order: migrate, then the code**
  (the new code against the old schema would 500 a bid whose deadline passes the old stop).
- Downgrade re-adds the CHECK by name, `NOT VALID` (a drop that ran past the old stop would fail validation;
  new writes are checked again), and drops the comment.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0016_no_hard_stop"
down_revision: str | None = "0015_drop_codes_catalogue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HARD_STOP = "drops_deadline_within_hard_stop"  # the name the downgrade gives it (0001 left it unnamed)
COLUMN_NOTE = "unused since 0016 (B26, ADR-020): no hard stop; admin create stores it until B26b"

UPGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    """
    DO $$
    DECLARE
      names text[];
    BEGIN
      SELECT array_agg(c.conname::text ORDER BY c.conname) INTO names
        FROM pg_catalog.pg_constraint c
       WHERE c.conrelid = 'public.drops'::regclass AND c.contype = 'c'
         AND pg_catalog.pg_get_constraintdef(c.oid) LIKE '%max_duration_s%'
         AND pg_catalog.pg_get_constraintdef(c.oid) LIKE '%deadline_at%';
      IF coalesce(pg_catalog.array_length(names, 1), 0) <> 1 THEN
        RAISE EXCEPTION 'expected one hard-stop CHECK on drops, found %', names;
      END IF;
      EXECUTE pg_catalog.format('ALTER TABLE public.drops DROP CONSTRAINT %I', names[1]);
    END $$
    """,
    f"COMMENT ON COLUMN drops.max_duration_s IS '{COLUMN_NOTE}'",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute("COMMENT ON COLUMN drops.max_duration_s IS NULL")
    op.execute(
        f"ALTER TABLE drops ADD CONSTRAINT {HARD_STOP} CHECK (deadline_at IS NULL OR started_at IS NULL "
        "OR deadline_at <= started_at + make_interval(secs => max_duration_s) "
        "+ paused_total_ms * interval '1 millisecond') NOT VALID"
    )
