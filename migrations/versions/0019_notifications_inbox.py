"""B22a: the notifications inbox (joint plan A8; plan D1, D4, D6, D7).

Revision ID: 0019_notifications_inbox
Revises: 0018_entry_fee_ack
Create Date: 2026-11-28

0001–0018 are committed, so they are never edited (CLAUDE.md).

- **`inbox_notifications`**: the IN_APP channel, one row per (user, type, reference). Its own table, not
  B10's `notifications` (the SMS/push send queue, forward only from PENDING and never deleted: plan D1).
  OUTBID is one row per user and drop (`ref_id` = the drop), moved forward in place by a later bid (`seq`).
  `params` hold only the contract's keys (`Notification.params`), each of its JSON type: a public handle,
  amounts, times, a status; never a phone number or a mask (rule 11). `created_at` (an OUTBID's last update)
  and `read_at` are the database clock, to the millisecond.
- **No foreign keys** (plan D4). A foreign-key check takes a key-share lock on the row it references: an
  OUTBID insert for a running drop would then wait on a bid's row lock of that drop, and the bid on the
  worker. The ids come from the server's own rows (registrations, bids, awards), never from a client.
- **`guard_inbox_notification()`**: ids, user, drop, type and reference never change; a row changes only by a
  read mark (`read_at` from NULL to now, nothing else) or, for OUTBID, a forward update (a higher `seq`, a new
  `created_at` = now, unread again); an inserted row is unread, at now; a row is deleted only 90 days (2160 h,
  as 0011's claim purge) after its `created_at`.
- **`inbox_outbid_progress`**: how far the worker's OUTBID pass has read each drop's bids (it starts at 0, a
  seq only moves forward, `updated_at` is the database clock; deleted 90 days after its last move).
  `guard_inbox_outbid_progress()` holds that.
- Both guards are hardened as every guard since 0001: owned by `drop_migrator`, a fixed `search_path`, not
  SECURITY DEFINER, no EXECUTE for PUBLIC.
- `drop_app` reads, writes and (the purge) deletes both. `drop_readonly` (the gateway's and the invariants')
  reads neither: nothing it runs needs a player's notices (B22a security-privacy NIT 1, least privilege).

Runs as `drop_migrator`; statements one by one (asyncpg prepares each). Only new tables: no existing table is
locked.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0019_notifications_inbox"
down_revision: str | None = "0018_entry_fee_ack"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TYPES = (
    "'OUTBID','PRIZE_WAITING','DROP_STARTING','WINNER_ANNOUNCED','DROP_CANCELLED','DROP_POSTPONED',"
    "'CLAIM_UPDATE','DEMO_CREDIT'"
)
PARAM_KEYS = "'handle','amountSantim','startAt','previousStartAt','nextFeeSantim','status'"
RETENTION = "interval '2160 hours'"  # 90 days of 24 h (core.inbox.RETENTION_MS)
# The database clock of this statement, to the millisecond (the trigger's lower bound allows the transaction's
# start: a default evaluated earlier in a long transaction is still its own clock).
NOW_LOW = "date_trunc('milliseconds', transaction_timestamp())"
FUNCTIONS = ("guard_inbox_notification", "guard_inbox_outbid_progress")

UPGRADE: tuple[str, ...] = (
    f"""
    CREATE TABLE inbox_notifications (
      id uuid PRIMARY KEY,
      user_id uuid NOT NULL,
      drop_id uuid,
      type text NOT NULL CHECK (type IN ({TYPES})),
      ref_id uuid NOT NULL,
      params jsonb NOT NULL DEFAULT '{{}}'::jsonb CHECK (jsonb_typeof(params) = 'object'),
      seq bigint CHECK (seq >= 1),
      created_at timestamptz NOT NULL DEFAULT date_trunc('milliseconds', clock_timestamp()),
      read_at timestamptz,
      UNIQUE (user_id, type, ref_id),
      CONSTRAINT inbox_notifications_param_keys
        CHECK ((params - ARRAY[{PARAM_KEYS}]::text[]) = '{{}}'::jsonb),
      CONSTRAINT inbox_notifications_param_types CHECK (
        coalesce(jsonb_typeof(params->'handle'), 'string') = 'string'
        AND coalesce(jsonb_typeof(params->'amountSantim'), 'number') = 'number'
        AND coalesce(jsonb_typeof(params->'nextFeeSantim'), 'null') IN ('number', 'null')
        AND coalesce(jsonb_typeof(params->'startAt'), 'string') = 'string'
        AND coalesce(jsonb_typeof(params->'previousStartAt'), 'string') = 'string'
        AND coalesce(jsonb_typeof(params->'status'), 'string') = 'string'),
      CONSTRAINT inbox_notifications_seq_iff_outbid CHECK ((type = 'OUTBID') = (seq IS NOT NULL)),
      CONSTRAINT inbox_notifications_drop_unless_credit CHECK ((drop_id IS NULL) = (type = 'DEMO_CREDIT')),
      CONSTRAINT inbox_notifications_created_ms CHECK (created_at = date_trunc('milliseconds', created_at)),
      CONSTRAINT inbox_notifications_read_ms CHECK (read_at = date_trunc('milliseconds', read_at)),
      CONSTRAINT inbox_notifications_read_after_created CHECK (read_at >= created_at)
    )
    """,
    # the inbox, newest first (GET /me/notifications), the bell's count, and the purge
    "CREATE INDEX inbox_notifications_user_idx ON inbox_notifications (user_id, created_at DESC, id DESC)",
    "CREATE INDEX inbox_notifications_unread_idx ON inbox_notifications (user_id, created_at) "
    "WHERE read_at IS NULL",
    "CREATE INDEX inbox_notifications_created_idx ON inbox_notifications (created_at)",
    f"""
    CREATE FUNCTION guard_inbox_notification() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN
        IF OLD.created_at > clock_timestamp() - {RETENTION} THEN
          RAISE EXCEPTION 'an inbox notification is deleted only 90 days after it was written'
            USING ERRCODE = 'check_violation';
        END IF;
        RETURN OLD;
      END IF;
      IF TG_OP = 'INSERT' THEN
        IF NEW.read_at IS NOT NULL OR NEW.created_at NOT BETWEEN {NOW_LOW} AND clock_timestamp() THEN
          RAISE EXCEPTION 'an inbox notification starts unread, at the database clock'
            USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
      END IF;
      IF (NEW.id, NEW.user_id, NEW.drop_id, NEW.type, NEW.ref_id)
         IS DISTINCT FROM (OLD.id, OLD.user_id, OLD.drop_id, OLD.type, OLD.ref_id) THEN
        RAISE EXCEPTION 'an inbox notification never changes its owner, drop or type'
          USING ERRCODE = 'check_violation';
      END IF;
      IF NEW IS NOT DISTINCT FROM OLD THEN
        RETURN NEW;
      END IF;
      -- a read mark: read_at from NULL to now, nothing else
      IF OLD.read_at IS NULL AND NEW.read_at IS NOT NULL
         AND (NEW.params, NEW.seq, NEW.created_at) IS NOT DISTINCT FROM (OLD.params, OLD.seq, OLD.created_at)
         AND NEW.read_at BETWEEN {NOW_LOW} AND clock_timestamp() THEN
        RETURN NEW;
      END IF;
      -- an OUTBID moved forward by a later bid: unread again, at now
      IF NEW.type = 'OUTBID' AND NEW.seq > OLD.seq AND NEW.read_at IS NULL
         AND NEW.created_at >= OLD.created_at
         AND NEW.created_at BETWEEN {NOW_LOW} AND clock_timestamp() THEN
        RETURN NEW;
      END IF;
      RAISE EXCEPTION 'an inbox notification changes only by a read mark or an outbid moving forward'
        USING ERRCODE = 'check_violation';
    END $$
    """,
    "CREATE TRIGGER inbox_notifications_guard BEFORE INSERT OR UPDATE OR DELETE ON inbox_notifications "
    "FOR EACH ROW EXECUTE FUNCTION guard_inbox_notification()",
    """
    CREATE TABLE inbox_outbid_progress (
      drop_id uuid PRIMARY KEY,
      seq bigint NOT NULL CHECK (seq >= 0),
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
    )
    """,
    "CREATE INDEX inbox_outbid_progress_updated_idx ON inbox_outbid_progress (updated_at)",
    f"""
    CREATE FUNCTION guard_inbox_outbid_progress() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN
        IF OLD.updated_at > clock_timestamp() - {RETENTION} THEN
          RAISE EXCEPTION 'outbid progress is deleted only 90 days after it last moved'
            USING ERRCODE = 'check_violation';
        END IF;
        RETURN OLD;
      END IF;
      IF NEW.updated_at NOT BETWEEN transaction_timestamp() AND clock_timestamp() THEN
        RAISE EXCEPTION 'outbid progress moves at the database clock' USING ERRCODE = 'check_violation';
      END IF;
      IF TG_OP = 'INSERT' THEN
        IF NEW.seq <> 0 THEN
          RAISE EXCEPTION 'outbid progress starts at 0' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
      END IF;
      IF NEW.drop_id IS DISTINCT FROM OLD.drop_id OR NEW.seq < OLD.seq THEN
        RAISE EXCEPTION 'outbid progress only moves forward' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER inbox_outbid_progress_guard BEFORE INSERT OR UPDATE OR DELETE ON inbox_outbid_progress "
    "FOR EACH ROW EXECUTE FUNCTION guard_inbox_outbid_progress()",
    *(f"REVOKE EXECUTE ON FUNCTION {name}() FROM PUBLIC" for name in FUNCTIONS),
    "REVOKE ALL ON inbox_notifications, inbox_outbid_progress FROM PUBLIC",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON inbox_notifications, inbox_outbid_progress TO drop_app",
)

DOWNGRADE: tuple[str, ...] = (
    "DROP TABLE IF EXISTS inbox_outbid_progress",
    "DROP TABLE IF EXISTS inbox_notifications",
    "DROP FUNCTION IF EXISTS guard_inbox_outbid_progress()",
    "DROP FUNCTION IF EXISTS guard_inbox_notification()",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
