"""B25: the two-admin postpone (ADR-013's amendment, ADR-020 §5; plan D4, D5, D10).

Revision ID: 0023_admin_postpone
Revises: 0022_delivery_photo
Create Date: 2026-12-01

0001–0022 are committed, so they are never edited (CLAUDE.md).

- **`admin_approvals`** takes the postpone:
  - its closed `kind` CHECK (0005's `admin_approvals_kind_check`) is replaced by one that also allows
    `DROP_POSTPONE`. 0005's CASE CHECK already puts the new kind in its drop branch, and its one-PENDING index
    (drop, kind, requester) covers it;
  - **`start_at timestamptz`**, the requested new start: millisecond-aligned, and set exactly for
    `DROP_POSTPONE` (`admin_approvals_start_only_postpone`);
  - **`guard_admin_approval_write()`** (0005) is replaced with `start_at` among the columns an update never
    changes, so the start the approver applies is the requested one, bound in the database (not only in code).
    Otherwise the function is 0005's, word for word. `CREATE OR REPLACE` keeps its owner and grants; EXECUTE is
    revoked from PUBLIC again anyway.
- **`drops.postponed_from_start_at timestamptz`**, the drop's first start once an admin moved it (null unless
  moved): millisecond-aligned and always before `start_at` (`drops_postponed_before_start`: a start only moves
  later). **Set once:** `guard_postponed_from()` (trigger `drops_postponed_from_guard`, `BEFORE UPDATE OF
  postponed_from_start_at`, only when it changes) lets it go from NULL to the drop's start of that moment, on a
  SCHEDULED drop that stays SCHEDULED and moves to a later start, and never changes it again; an INSERT never
  sets it (`drops_postponed_from_insert_guard`, only when it is given). Triggers of their own, as 0015's
  `drops_code_frozen`: 0003's `guard_drop_terms` (it runs on every bid's UPDATE) is untouched, and
  no bid statement names the column, so the bid path pays nothing but the CHECKs. `start_at` itself gets no
  trigger (plan D10: tests and the load scenario move a SCHEDULED drop's start back in SQL to make it due).
- **`notice_fanouts`** is keyed per start for the reminders (plan D4): **`start_at timestamptz`**, the start a
  reminder fan-out was for, set exactly for the reminder kinds (`notice_fanouts_start_only_reminders`); the
  existing reminder rows are backfilled from `drops.start_at` (no drop's start ever moved before 0023); the
  primary key `(drop_id, kind)` becomes `UNIQUE NULLS NOT DISTINCT (drop_id, kind, start_at)`
  (`notice_fanouts_once`; PostgreSQL 15+), so every other kind stays once per drop and a postponed drop gets its
  reminder again for its new start. The app's `ON CONFLICT DO NOTHING` names no target, so it uses the new key.
  A reminder mark inserted without its start (a worker older than 0023) takes the drop's start of that moment
  (`fill_reminder_start()`, trigger `notice_fanouts_reminder_start`), as the backfill does.
- **Between drops** (as 0021): `lock_timeout` 2 s, then `drops` in ACCESS EXCLUSIVE mode (the ADD COLUMN needs
  it, and every bid's `FOR UPDATE` would queue behind a waiting lock), then 55006 `object_in_use` while a drop is
  LIVE or PAUSED or SCHEDULED to start within 20 minutes (no 15-minute reminder window falls in the deploy: an old
  worker's mark has no start and 0023's CHECK refuses it). **Deploy order** (contract-keeper MAJOR 1): migrate,
  then the worker and the gateways, then the API (the new code reads `postponed_from_start_at` and
  `notice_fanouts.start_at`; an old gateway would strip `postponed`'s start); no postpone until every process runs
  the new code. Roll the code back first to undo it. **After the first postpone the migration can't be undone**
  (approvals are never deleted): rolling the code back past B25 is forward-fix only. Old code then runs on 0023's
  schema: its reminder marks are filled by the trigger above, but its `GET /admin/drops` can't list a PENDING
  postpone (500), so let pending postpone requests expire first (15 min) and approve none meanwhile.
- **Downgrade** refuses (55006) while a `DROP_POSTPONE` approval exists (0005's no-delete trigger keeps them) or a
  drop has two reminder fan-outs of one kind (a moved start), and otherwise drops everything above (the first
  starts of moved drops are lost) and puts 0005's kind CHECK, guard and 0011's primary key back.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0023_admin_postpone"
down_revision: str | None = "0022_delivery_photo"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REMINDER_KINDS = "'REMINDER_15M','REMINDER_1M'"
KINDS_0005 = "'DROP_PAUSE','DROP_RESUME','DROP_CANCEL','ADMIN_ADJUSTMENT'"
KINDS = "'DROP_PAUSE','DROP_RESUME','DROP_CANCEL','DROP_POSTPONE','ADMIN_ADJUSTMENT'"
COLUMN_NOTE = (  # no quote in it: it is spliced into the COMMENT's literal
    "B25: the first start of a drop an admin postponed, kept through later postpones; NULL unless moved"
)

_BETWEEN_DROPS = """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.drops WHERE status IN ('LIVE', 'PAUSED')
                 OR (status = 'SCHEDULED' AND start_at <= clock_timestamp() + interval '20 minutes')) THEN
        RAISE EXCEPTION 'a drop is live, paused or about to start: apply 0023 between drops'
          USING ERRCODE = 'object_in_use';
      END IF;
    END $$
    """

# 0005's guard with `start_at` in the unchanged columns (the one line marked below); nothing else differs.
_GUARD_BODY = """
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'PENDING' OR NEW.approved_by IS NOT NULL THEN
          RAISE EXCEPTION 'an approval request starts PENDING, with no approver'
            USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.requested_at > clock_timestamp()
           OR NEW.requested_at < clock_timestamp() - interval '1 minute' THEN
          RAISE EXCEPTION 'an approval request is stamped with the DB clock' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
      END IF;
      IF OLD.status <> 'PENDING' OR NEW.status NOT IN ('APPROVED','EXPIRED','SUPERSEDED')
         OR NEW.id <> OLD.id OR NEW.kind <> OLD.kind
         OR NEW.drop_id IS DISTINCT FROM OLD.drop_id OR NEW.user_id IS DISTINCT FROM OLD.user_id
         OR NEW.amount_santim IS DISTINCT FROM OLD.amount_santim OR NEW.reason <> OLD.reason
         OR NEW.requested_by <> OLD.requested_by OR NEW.requested_at <> OLD.requested_at
         OR NEW.expires_at <> OLD.expires_at{start_at}
      THEN
        RAISE EXCEPTION 'an approval request only goes PENDING -> APPROVED or EXPIRED, unchanged otherwise'
          USING ERRCODE = 'check_violation';
      END IF;
      IF NEW.status = 'APPROVED'
         AND (NEW.approved_by = OLD.requested_by OR clock_timestamp() >= OLD.expires_at) THEN
        RAISE EXCEPTION 'an approval needs a second admin, before the request expires'
          USING ERRCODE = 'check_violation';
      END IF;
      IF NEW.status = 'APPROVED' AND (NEW.approved_at > clock_timestamp()
           OR NEW.approved_at < clock_timestamp() - interval '1 minute'
           OR NEW.approved_at < OLD.requested_at) THEN
        RAISE EXCEPTION 'an approval is stamped with the DB clock' USING ERRCODE = 'check_violation';
      END IF;
      IF NEW.status = 'SUPERSEDED' AND (OLD.drop_id IS NULL OR NOT EXISTS (
           SELECT 1 FROM public.admin_approvals o
           WHERE o.drop_id = OLD.drop_id AND o.kind = OLD.kind AND o.status = 'APPROVED'
             AND o.id <> OLD.id)) THEN
        RAISE EXCEPTION 'a request is set aside only once another one for this command on the drop was approved'
          USING ERRCODE = 'check_violation';
      END IF;
      IF NEW.status = 'EXPIRED' AND clock_timestamp() < OLD.expires_at THEN
        RAISE EXCEPTION 'an approval request expires only at its expires_at' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """
GUARD = "CREATE OR REPLACE FUNCTION guard_admin_approval_write() RETURNS trigger" + _GUARD_BODY.replace(
    "{start_at}", "\n         OR NEW.start_at IS DISTINCT FROM OLD.start_at"
)
GUARD_0005 = "CREATE OR REPLACE FUNCTION guard_admin_approval_write() RETURNS trigger" + _GUARD_BODY.replace(
    "{start_at}", ""
)

POSTPONED_FROM_GUARD = """
    CREATE FUNCTION guard_postponed_from() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF TG_OP = 'INSERT' THEN  -- a new drop has no first start to keep (security review NIT 2)
        RAISE EXCEPTION 'a drop''s first start is set once, by moving a scheduled drop to a later start'
          USING ERRCODE = 'check_violation';
      END IF;
      IF OLD.postponed_from_start_at IS NOT NULL OR NEW.postponed_from_start_at IS DISTINCT FROM OLD.start_at
         OR OLD.status <> 'SCHEDULED' OR NEW.status <> 'SCHEDULED' OR NEW.start_at <= OLD.start_at THEN
        RAISE EXCEPTION 'a drop''s first start is set once, by moving a scheduled drop to a later start'
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """

# B25 concurrency review MINOR 1: a reminder mark written without its start (a worker older than 0023: a
# rollback after the first postpone, or the minutes between the migration and the new worker) takes the drop's
# start of that moment, as the backfill does, so 0023's CHECK never refuses it.
FILL_REMINDER_START = f"""
    CREATE FUNCTION fill_reminder_start() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NEW.start_at IS NULL AND NEW.kind IN ({REMINDER_KINDS}) THEN
        SELECT d.start_at INTO NEW.start_at FROM public.drops d WHERE d.id = NEW.drop_id;
      END IF;
      RETURN NEW;
    END $$
    """

UPGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    _BETWEEN_DROPS,  # unlocked first: by mistake during a drop, refuse before queueing a lock its bids wait on
    "LOCK TABLE drops IN ACCESS EXCLUSIVE MODE",
    _BETWEEN_DROPS,
    # ---------------------------------------------------------------- admin_approvals
    "ALTER TABLE admin_approvals DROP CONSTRAINT admin_approvals_kind_check, "
    f"ADD CONSTRAINT admin_approvals_kind_check CHECK (kind IN ({KINDS})), "
    "ADD COLUMN start_at timestamptz "
    "CONSTRAINT admin_approvals_start_at_ms CHECK (start_at = date_trunc('milliseconds', start_at)), "
    "ADD CONSTRAINT admin_approvals_start_only_postpone "
    "CHECK ((kind = 'DROP_POSTPONE') = (start_at IS NOT NULL))",
    GUARD,
    "REVOKE EXECUTE ON FUNCTION guard_admin_approval_write() FROM PUBLIC",
    # ---------------------------------------------------------------- drops
    "ALTER TABLE drops ADD COLUMN postponed_from_start_at timestamptz "
    "CONSTRAINT drops_postponed_from_ms "
    "CHECK (postponed_from_start_at = date_trunc('milliseconds', postponed_from_start_at)), "
    "ADD CONSTRAINT drops_postponed_before_start CHECK (postponed_from_start_at < start_at)",
    f"COMMENT ON COLUMN drops.postponed_from_start_at IS '{COLUMN_NOTE}'",
    POSTPONED_FROM_GUARD,
    "REVOKE EXECUTE ON FUNCTION guard_postponed_from() FROM PUBLIC",
    "CREATE TRIGGER drops_postponed_from_guard BEFORE UPDATE OF postponed_from_start_at ON drops "
    "FOR EACH ROW WHEN (NEW.postponed_from_start_at IS DISTINCT FROM OLD.postponed_from_start_at) "
    "EXECUTE FUNCTION guard_postponed_from()",
    "CREATE TRIGGER drops_postponed_from_insert_guard BEFORE INSERT ON drops "
    "FOR EACH ROW WHEN (NEW.postponed_from_start_at IS NOT NULL) EXECUTE FUNCTION guard_postponed_from()",
    # ---------------------------------------------------------------- notice_fanouts
    "ALTER TABLE notice_fanouts ADD COLUMN start_at timestamptz "
    "CONSTRAINT notice_fanouts_start_at_ms CHECK (start_at = date_trunc('milliseconds', start_at))",
    "UPDATE notice_fanouts f SET start_at = d.start_at FROM drops d "
    f"WHERE d.id = f.drop_id AND f.kind IN ({REMINDER_KINDS})",
    "ALTER TABLE notice_fanouts DROP CONSTRAINT notice_fanouts_pkey, "
    "ADD CONSTRAINT notice_fanouts_start_only_reminders "
    f"CHECK ((kind IN ({REMINDER_KINDS})) = (start_at IS NOT NULL)), "
    "ADD CONSTRAINT notice_fanouts_once UNIQUE NULLS NOT DISTINCT (drop_id, kind, start_at)",
    FILL_REMINDER_START,
    "REVOKE EXECUTE ON FUNCTION fill_reminder_start() FROM PUBLIC",
    "CREATE TRIGGER notice_fanouts_reminder_start BEFORE INSERT ON notice_fanouts FOR EACH ROW "
    f"WHEN (NEW.start_at IS NULL AND NEW.kind IN ({REMINDER_KINDS})) EXECUTE FUNCTION fill_reminder_start()",
)

_DOWNGRADE_GUARD = """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.admin_approvals WHERE kind = 'DROP_POSTPONE') THEN
        RAISE EXCEPTION 'postpone approvals exist (never deleted): 0023 cannot be undone'
          USING ERRCODE = 'object_in_use';
      END IF;
      IF EXISTS (SELECT 1 FROM public.notice_fanouts GROUP BY drop_id, kind HAVING count(*) > 1) THEN
        RAISE EXCEPTION 'a postponed drop has a reminder fan-out per start: 0023 cannot be undone'
          USING ERRCODE = 'object_in_use';
      END IF;
    END $$
    """

DOWNGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    _BETWEEN_DROPS,
    "LOCK TABLE drops IN ACCESS EXCLUSIVE MODE",
    _BETWEEN_DROPS,
    _DOWNGRADE_GUARD,
    "DROP TRIGGER IF EXISTS notice_fanouts_reminder_start ON notice_fanouts",
    "DROP FUNCTION IF EXISTS fill_reminder_start()",
    "ALTER TABLE notice_fanouts DROP CONSTRAINT notice_fanouts_once, "
    "DROP CONSTRAINT notice_fanouts_start_only_reminders, DROP COLUMN start_at, "
    "ADD CONSTRAINT notice_fanouts_pkey PRIMARY KEY (drop_id, kind)",
    "DROP TRIGGER IF EXISTS drops_postponed_from_insert_guard ON drops",
    "DROP TRIGGER IF EXISTS drops_postponed_from_guard ON drops",
    "DROP FUNCTION IF EXISTS guard_postponed_from()",
    "ALTER TABLE drops DROP COLUMN postponed_from_start_at",  # its CHECKs and comment go with it
    GUARD_0005,
    "REVOKE EXECUTE ON FUNCTION guard_admin_approval_write() FROM PUBLIC",
    "ALTER TABLE admin_approvals DROP CONSTRAINT admin_approvals_start_only_postpone, DROP COLUMN start_at, "
    "DROP CONSTRAINT admin_approvals_kind_check, "
    f"ADD CONSTRAINT admin_approvals_kind_check CHECK (kind IN ({KINDS_0005}))",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
