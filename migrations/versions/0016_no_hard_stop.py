"""B26a: no hard stop (ADR-020, O4; plan §4). The owner, 27 Nov 2026: "Yes A" (the CHECK dropped, no replacement).

Revision ID: 0016_no_hard_stop
Revises: 0015_drop_codes_catalogue
Create Date: 2026-11-27

0001–0015 are committed, so they are never edited (CLAUDE.md).

- **0001's hard-stop CHECK on `drops` goes** (`deadline_at <= started_at + max_duration_s + paused_total_ms`,
  "the safety stop always wins"): a drop has no maximum length and no safety stop (O4), so a deadline past
  `started_at + max_duration_s` is a normal deadline now. 0001 left it unnamed, so Postgres named it by its
  rule for a CHECK over several columns: `drops_check` for the first (entry fee + ladder), **`drops_check1`**
  for this one. The `DO` block refuses unless `drops_check1` is exactly that CHECK (it names both
  `max_duration_s` and `deadline_at`); then a plain `DROP CONSTRAINT`. No dynamic SQL, so `tools/selection.py`
  reads the table (B13d).
- **No replacement guard** (the owner, plan §6.1 Q2 = A): the code and `core.clock` keep "a deadline never moves
  earlier" (properties, golden, B06's soak); pause and cancel (two admins) and B12a's drop-length alert are the
  mitigations. B12c's optional "`deadline_at` never decreases" trigger stays optional there.
- **`drops.max_duration_s` stays** `NOT NULL DEFAULT 10800 CHECK (> 0)`: admin create still takes and stores it
  until B26b, and the views read it; nothing enforces it any more. A column comment says so. 0003's
  `guard_drop_terms` (`<>`) stays right: the column is never NULL.
- **Never while a drop runs** (concurrency review MINOR 1, as 0015): `lock_timeout` 2 s, `drops` in ACCESS
  EXCLUSIVE mode first (the lock `DROP CONSTRAINT` needs; while it waits behind a reader, every bid's
  `FOR UPDATE` queues behind it, and a bid's time is the database clock after its lock, rule 2), then 55006
  `object_in_use` if any drop is LIVE or PAUSED. Apply it between drops.
- **Deploy order: migrate, then the code**, and no mixed versions while a drop runs (concurrency review MINOR 3):
  the old code raises on a deadline past its drop's own `max_duration_s` (not only 3 h: a drop's stored value can
  be shorter), so a bid or a resume an old process handles on such a drop answers 500 until it ends. Roll the code
  back only between drops, or cancel such a drop first.
- **Downgrade** (concurrency review MINOR 2): refuses (55006) while a drop runs or while any drop breaks the old
  rule, then restores the CHECK under the same name, **VALID**, and drops the comment. (A `NOT VALID` CHECK still
  applies to every UPDATE of an old row: a drop that ran past its stop could never be closed or fulfilled.)

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0016_no_hard_stop"
down_revision: str | None = "0015_drop_codes_catalogue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HARD_STOP = "drops_check1"  # the name Postgres gave 0001's unnamed CHECK (its second over several columns)
COLUMN_NOTE = "unused since 0016 (B26, ADR-020): no hard stop; admin create stores it until B26b"

_BETWEEN_DROPS = """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.drops WHERE status IN ('LIVE', 'PAUSED')) THEN
        RAISE EXCEPTION 'a drop is live or paused: apply 0016 between drops' USING ERRCODE = 'object_in_use';
      END IF;
    END $$
    """
_OLD_RULE = (
    "deadline_at IS NULL OR started_at IS NULL OR deadline_at <= started_at "
    "+ make_interval(secs => max_duration_s) + paused_total_ms * interval '1 millisecond'"
)

UPGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    "LOCK TABLE drops IN ACCESS EXCLUSIVE MODE",
    _BETWEEN_DROPS,
    """
    DO $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_constraint c
         WHERE c.conrelid = 'public.drops'::regclass AND c.contype = 'c' AND c.conname = 'drops_check1'
           AND pg_catalog.pg_get_constraintdef(c.oid) LIKE '%max_duration_s%'
           AND pg_catalog.pg_get_constraintdef(c.oid) LIKE '%deadline_at%'
      ) THEN
        RAISE EXCEPTION 'drops_check1 is not 0001''s hard-stop CHECK: look before applying 0016'
          USING ERRCODE = 'object_not_in_prerequisite_state';
      END IF;
    END $$
    """,
    f"ALTER TABLE drops DROP CONSTRAINT {HARD_STOP}",
    f"COMMENT ON COLUMN drops.max_duration_s IS '{COLUMN_NOTE}'",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


DOWNGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    "LOCK TABLE drops IN ACCESS EXCLUSIVE MODE",
    _BETWEEN_DROPS,
    f"""
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.drops WHERE NOT ({_OLD_RULE})) THEN
        RAISE EXCEPTION 'a drop ran past its old hard stop: 0016 can''t be undone over it'
          USING ERRCODE = 'object_in_use';
      END IF;
    END $$
    """,
    "COMMENT ON COLUMN drops.max_duration_s IS NULL",
    f"ALTER TABLE drops ADD CONSTRAINT {HARD_STOP} CHECK ({_OLD_RULE})",
)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
