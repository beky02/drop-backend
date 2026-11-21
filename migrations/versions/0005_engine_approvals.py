"""B07: two-admin approvals and the ADMIN_ADJUSTMENT guard, drop engine state, the drop status guard, restored
free tokens.

Revision ID: 0005_engine_approvals
Revises: 0004_bids
Create Date: 2026-11-21

- `admin_approvals` (B07 plan D8, D18): one row per pause / resume / cancel request, or per ledger adjustment.
  A request is inserted PENDING by one admin, stamped with the DB clock and open for at most 24 h; another
  admin approves it (PENDING → APPROVED), it expires (PENDING → EXPIRED, only once `expires_at` has passed),
  or it is set aside because another admin's request for the same command on that drop was applied (PENDING →
  SUPERSEDED). `guard_admin_approval_write` refuses everything else: an approval by the requester, an approval
  after `expires_at` (on the DB clock), backdated or future times, any change to the request itself, and
  leaving a final status. One PENDING request per (drop, kind, requester): one admin can't hold the slot for
  everyone (review). No DELETE (grant and trigger).
- ADR-009 amendment (B04 decision 1): `require_approved_admin_adjustment` refuses an `ADMIN_ADJUSTMENT` ledger
  row unless `ref_id` names an APPROVED adjustment approval for the same user and signed amount, approved by
  an admin other than the requester, booked before the approval's `expires_at`. A unique index lets each
  approval back at most one entry. Amounts are capped at ETB 1,000 (PRD §8) on the approval. ADMIN_ADJUSTMENT
  stays outside the flags (corrections must work with them off).
- `drops`: `funding_checked_at` (the T−30 min gate ran; plan D13), `phase_soon_index` (the last phase
  announced by `phase.soon`), `cancel_reason` (the public reason, only on a CANCELLED drop, and final once
  set; plan D12).
- `drops_status_guard` (plan D2): only the lifecycle transitions of TDD §3.2, minus POSTPONED → SCHEDULED (a
  reschedule is a new drop, B05 D14). A final status never goes back to LIVE (the B06 bid path caches final
  statuses), and POSTPONED never changes.
- `free_tokens.restores_bid_id` (plan D5): the token given back for a FREE_TOKEN bid of a cancelled drop, at most
  one per bid; `require_restorable_token_bid` checks it is the bidder's, for a token bid, in a CANCELLED drop.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0005_engine_approvals"
down_revision: str | None = "0004_bids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ADJUSTMENT_CAP_SANTIM = 100_000  # PRD §8: manual adjustments never above ETB 1,000


def _ms(col: str) -> str:
    return f"CHECK ({col} = date_trunc('milliseconds', {col}))"


UPGRADE: tuple[str, ...] = (
    # ------------------------------------------------------------------ approvals
    f"""
    CREATE TABLE admin_approvals (
      id uuid PRIMARY KEY,
      kind text NOT NULL CHECK (kind IN ('DROP_PAUSE','DROP_RESUME','DROP_CANCEL','ADMIN_ADJUSTMENT')),
      drop_id uuid REFERENCES drops,
      user_id uuid REFERENCES users,
      amount_santim bigint,
      reason text NOT NULL CHECK (length(reason) BETWEEN 5 AND 500),
      requested_by uuid NOT NULL,
      requested_at timestamptz NOT NULL {_ms("requested_at")},
      expires_at timestamptz NOT NULL {_ms("expires_at")},
      status text NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING','APPROVED','EXPIRED','SUPERSEDED')),
      approved_by uuid,
      approved_at timestamptz {_ms("approved_at")},
      approval_note text CHECK (length(approval_note) BETWEEN 5 AND 500),
      CHECK (expires_at > requested_at AND expires_at <= requested_at + interval '24 hours'),
      CHECK (CASE WHEN kind = 'ADMIN_ADJUSTMENT'
                  THEN drop_id IS NULL AND user_id IS NOT NULL AND amount_santim IS NOT NULL
                       AND amount_santim <> 0 AND abs(amount_santim) <= {ADJUSTMENT_CAP_SANTIM}
                  ELSE drop_id IS NOT NULL AND user_id IS NULL AND amount_santim IS NULL END),
      CHECK ((status = 'APPROVED') = (approved_by IS NOT NULL)),
      CHECK ((approved_by IS NULL) = (approved_at IS NULL)),
      CHECK ((approved_by IS NULL) = (approval_note IS NULL))
    )
    """,
    "CREATE UNIQUE INDEX admin_approvals_one_pending_uq "
    "ON admin_approvals (drop_id, kind, requested_by) "
    "WHERE status = 'PENDING' AND drop_id IS NOT NULL",
    "CREATE INDEX admin_approvals_drop_idx ON admin_approvals (drop_id, requested_at) WHERE drop_id IS NOT NULL",
    """
    CREATE FUNCTION guard_admin_approval_write() RETURNS trigger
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
         OR NEW.expires_at <> OLD.expires_at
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
    """,
    "REVOKE EXECUTE ON FUNCTION guard_admin_approval_write() FROM PUBLIC",
    "CREATE TRIGGER admin_approvals_write_guard BEFORE INSERT OR UPDATE ON admin_approvals FOR EACH ROW "
    "EXECUTE FUNCTION guard_admin_approval_write()",
    "CREATE TRIGGER admin_approvals_no_delete BEFORE DELETE ON admin_approvals FOR EACH ROW "
    "EXECUTE FUNCTION forbid_mutation()",
    "CREATE TRIGGER admin_approvals_no_truncate BEFORE TRUNCATE ON admin_approvals FOR EACH STATEMENT "
    "EXECUTE FUNCTION forbid_mutation()",
    "REVOKE ALL ON admin_approvals FROM PUBLIC",
    "GRANT SELECT ON admin_approvals TO drop_readonly",
    "GRANT SELECT, INSERT, UPDATE ON admin_approvals TO drop_app",
    # ------------------------------------------------------------------ ADR-009 amendment: ADMIN_ADJUSTMENT
    """
    CREATE FUNCTION require_approved_admin_adjustment() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM public.admin_approvals a
        WHERE a.id = NEW.ref_id AND a.kind = 'ADMIN_ADJUSTMENT' AND a.status = 'APPROVED'
          AND a.user_id = NEW.user_id AND a.amount_santim = NEW.amount_santim
          AND a.approved_by IS NOT NULL AND a.approved_by <> a.requested_by
          AND clock_timestamp() < a.expires_at
      ) THEN
        RAISE EXCEPTION 'ADMIN_ADJUSTMENT needs an approval by two different admins for this user and amount, '
          'booked before it expires' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "REVOKE EXECUTE ON FUNCTION require_approved_admin_adjustment() FROM PUBLIC",
    "CREATE TRIGGER ledger_entries_admin_adjustment_approval BEFORE INSERT ON ledger_entries FOR EACH ROW "
    "WHEN (NEW.type = 'ADMIN_ADJUSTMENT') EXECUTE FUNCTION require_approved_admin_adjustment()",
    "CREATE UNIQUE INDEX ledger_entries_one_entry_per_approval_uq ON ledger_entries (ref_id) "
    "WHERE type = 'ADMIN_ADJUSTMENT'",
    # ------------------------------------------------------------------ drops: engine state
    f"ALTER TABLE drops ADD COLUMN funding_checked_at timestamptz {_ms('funding_checked_at')}",
    "ALTER TABLE drops ADD COLUMN phase_soon_index smallint NOT NULL DEFAULT 0 CHECK (phase_soon_index >= 0)",
    "ALTER TABLE drops ADD COLUMN cancel_reason text CHECK (length(cancel_reason) BETWEEN 5 AND 500)",
    "ALTER TABLE drops ADD CONSTRAINT drops_cancel_reason_only_cancelled "
    "CHECK (cancel_reason IS NULL OR status = 'CANCELLED')",
    """
    CREATE FUNCTION forbid_cancel_reason_change() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      RAISE EXCEPTION 'a cancel reason is final once set' USING ERRCODE = 'check_violation';
    END $$
    """,
    "REVOKE EXECUTE ON FUNCTION forbid_cancel_reason_change() FROM PUBLIC",
    "CREATE TRIGGER drops_cancel_reason_frozen BEFORE UPDATE OF cancel_reason ON drops FOR EACH ROW "
    "WHEN (OLD.cancel_reason IS NOT NULL AND NEW.cancel_reason IS DISTINCT FROM OLD.cancel_reason) "
    "EXECUTE FUNCTION forbid_cancel_reason_change()",
    "CREATE INDEX drops_scheduled_start_idx ON drops (start_at) WHERE status = 'SCHEDULED'",
    """
    CREATE FUNCTION guard_drop_status() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
           (OLD.status = 'DRAFT' AND NEW.status = 'SCHEDULED')
        OR (OLD.status = 'SCHEDULED' AND NEW.status IN ('LIVE','POSTPONED','CANCELLED'))
        OR (OLD.status = 'LIVE' AND NEW.status IN ('PAUSED','CLOSED','AWARDED','NO_WINNER','CANCELLED'))
        OR (OLD.status = 'PAUSED' AND NEW.status IN ('LIVE','CANCELLED'))
        OR (OLD.status = 'CLOSED' AND NEW.status IN ('AWARDED','NO_WINNER'))
        OR (OLD.status = 'AWARDED' AND NEW.status IN ('FULFILLED','FORFEITED')))
      THEN
        RAISE EXCEPTION 'drop status % -> % is not a lifecycle transition', OLD.status, NEW.status
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "REVOKE EXECUTE ON FUNCTION guard_drop_status() FROM PUBLIC",
    "CREATE TRIGGER drops_status_guard BEFORE UPDATE OF status ON drops FOR EACH ROW "
    "EXECUTE FUNCTION guard_drop_status()",
    # ------------------------------------------------------------------ free tokens given back on cancel
    "ALTER TABLE free_tokens ADD COLUMN restores_bid_id uuid UNIQUE REFERENCES bids",
    "ALTER TABLE free_tokens ADD CONSTRAINT free_tokens_restore_not_daily "
    "CHECK (restores_bid_id IS NULL OR grant_day IS NULL)",
    """
    CREATE FUNCTION require_restorable_token_bid() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM public.bids b JOIN public.drops d ON d.id = b.drop_id
        WHERE b.id = NEW.restores_bid_id AND b.user_id = NEW.user_id AND b.paid_with = 'FREE_TOKEN'
          AND d.status = 'CANCELLED'
      ) OR NEW.used_bid_id IS NOT NULL OR NEW.voided_reason IS NOT NULL THEN
        RAISE EXCEPTION 'a restored token replaces its owner''s token bid in a cancelled drop'
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "REVOKE EXECUTE ON FUNCTION require_restorable_token_bid() FROM PUBLIC",
    "CREATE TRIGGER free_tokens_restore_link BEFORE INSERT ON free_tokens FOR EACH ROW "
    "WHEN (NEW.restores_bid_id IS NOT NULL) EXECUTE FUNCTION require_restorable_token_bid()",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS free_tokens_restore_link ON free_tokens")
    op.execute("DROP FUNCTION IF EXISTS require_restorable_token_bid()")
    op.execute("ALTER TABLE free_tokens DROP CONSTRAINT IF EXISTS free_tokens_restore_not_daily")
    op.execute("ALTER TABLE free_tokens DROP COLUMN IF EXISTS restores_bid_id")
    op.execute("DROP TRIGGER IF EXISTS drops_status_guard ON drops")
    op.execute("DROP FUNCTION IF EXISTS guard_drop_status()")
    op.execute("DROP INDEX IF EXISTS drops_scheduled_start_idx")
    op.execute("DROP TRIGGER IF EXISTS drops_cancel_reason_frozen ON drops")
    op.execute("DROP FUNCTION IF EXISTS forbid_cancel_reason_change()")
    op.execute("ALTER TABLE drops DROP CONSTRAINT IF EXISTS drops_cancel_reason_only_cancelled")
    for col in ("cancel_reason", "phase_soon_index", "funding_checked_at"):
        op.execute(f"ALTER TABLE drops DROP COLUMN IF EXISTS {col}")
    op.execute("DROP INDEX IF EXISTS ledger_entries_one_entry_per_approval_uq")
    op.execute("DROP TRIGGER IF EXISTS ledger_entries_admin_adjustment_approval ON ledger_entries")
    op.execute("DROP FUNCTION IF EXISTS require_approved_admin_adjustment()")
    op.execute("DROP TABLE IF EXISTS admin_approvals")
    op.execute("DROP FUNCTION IF EXISTS guard_admin_approval_write()")
