"""B10: prize claims by phone call (guards, the 90-day purge) and the notification tables.

Revision ID: 0011_claims_notifications
Revises: 0010_webhook_hardening
Create Date: 2026-11-23

0001–0010 are committed, so they are never edited (CLAUDE.md).

- **`prize_claims`** (plan §2.1, D3, D13): `contact_phone` may become NULL, but only through the purge, 90 days
  after the claim ended (`finished_at`, set when it becomes DELIVERED or FORFEITED); `round_started_at` marks the
  current round of calls. `prize_claims_guard` mirrors `core.claims.ALLOWED_TRANSITIONS`: a claim starts
  DETAILS_CONFIRMED, `drop_id` and `recipient_name` never change, the phone changes only before a delivery is
  agreed, and an ended claim changes only by the purge. `finished_at` and `delivered_at` are the DB clock of
  the transaction that ends the claim (so the 90 days can't be faked). OUT_FOR_DELIVERY needs
  `PRIZE_FULFILLMENT_ENABLED` (plan D16, ADR-009's `require_feature_flag`). The app role loses DELETE (granted in
  0001 for a purge that would have destroyed the delivery record).
- **What `drop_readonly` reads** (B10 security review): of a claim only its status columns (not the phone, the
  name, the address or the proof); of a call attempt not the note; of `admin_idempotency_keys` not the stored
  response or the request hash (they hold claims); of `idempotency_keys` not the request hash (a claim's is a
  hash of the contact phone, which can be brute-forced).
- **`awards`**: `fulfilment_status` gets its values (UNCLAIMED → CLAIMED → FULFILLED, UNCLAIMED/CLAIMED →
  FORFEITED: `core.claims.AWARD_TRANSITIONS`), and the rest of an award never changes.
- **Notifications** (plan §2.2): `notifications` (one row per user, kind, channel and reference; no text and no
  phone number), `notice_fanouts` (a drop's fan-out is done), `notification_cursor` (how far the `drops` outbox
  topic was read). A partial index serves that read.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0011_claims_notifications"
down_revision: str | None = "0010_webhook_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "'REMINDER_15M','REMINDER_1M','RESULT_WON','RESULT_LOST','NO_WINNER','POSTPONED','CANCELLED',"
    "'NEW_DROP','CLAIM_UNREACHABLE'"
)
FANOUT_KINDS = "'REMINDER_15M','REMINDER_1M','RESULT','POSTPONED','CANCELLED','NEW_DROP'"
SKIP_REASONS = "'OPTED_OUT','CAP','USER_INACTIVE','DROP_NOT_SCHEDULED','NO_CHANNEL'"
# What drop_readonly may read of a claim: not the phone, not the address (`agreed_slot`).
CLAIM_READ_COLUMNS = "drop_id, status, delivered_at, updated_at, round_started_at, finished_at, contact_purged_at"
ATTEMPT_READ_COLUMNS = "id, drop_id, agent_id, attempted_at, outcome"
ADMIN_KEY_READ_COLUMNS = "admin_id, key, status_code, created_at"
FUNCTIONS = ("guard_prize_claim", "guard_award", "guard_notification", "guard_notification_cursor")
RETENTION = "interval '2160 hours'"  # 90 days of 24 h (core.claims.CONTACT_RETENTION_MS)

UPGRADE: tuple[str, ...] = (
    # ------------------------------------------------------------------ prize_claims
    "ALTER TABLE prize_claims ALTER COLUMN contact_phone DROP NOT NULL, "
    "ADD COLUMN round_started_at timestamptz, ADD COLUMN finished_at timestamptz, "
    "ADD COLUMN contact_purged_at timestamptz",
    "UPDATE prize_claims SET round_started_at = updated_at",
    "UPDATE prize_claims SET finished_at = coalesce(delivered_at, updated_at) "
    "WHERE status IN ('DELIVERED','FORFEITED')",
    "ALTER TABLE prize_claims ALTER COLUMN round_started_at SET NOT NULL",
    "ALTER TABLE prize_claims "
    "ADD CONSTRAINT prize_claims_name_present CHECK (length(recipient_name) BETWEEN 1 AND 200), "
    r"ADD CONSTRAINT prize_claims_phone_e164 CHECK (contact_phone ~ '^\+251[79][0-9]{8}$'), "
    "ADD CONSTRAINT prize_claims_purged_iff_no_phone "
    "CHECK ((contact_phone IS NULL) = (contact_purged_at IS NOT NULL)), "
    "ADD CONSTRAINT prize_claims_purged_after_end CHECK (contact_purged_at IS NULL OR finished_at IS NOT NULL), "
    "ADD CONSTRAINT prize_claims_finished_iff_final "
    "CHECK ((finished_at IS NOT NULL) = (status IN ('DELIVERED','FORFEITED'))), "
    "ADD CONSTRAINT prize_claims_delivered_has_proof "
    "CHECK (status <> 'DELIVERED' OR (delivered_at IS NOT NULL AND proof IS NOT NULL)), "
    "ADD CONSTRAINT prize_claims_slot_when_agreed "
    "CHECK (status NOT IN ('DELIVERY_AGREED','OUT_FOR_DELIVERY','DELIVERED') OR agreed_slot IS NOT NULL)",
    f"""
    CREATE FUNCTION guard_prize_claim() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'DETAILS_CONFIRMED' OR NEW.contact_phone IS NULL OR NEW.finished_at IS NOT NULL
           OR NEW.delivered_at IS NOT NULL OR NEW.proof IS NOT NULL OR NEW.agreed_slot IS NOT NULL THEN
          RAISE EXCEPTION 'a prize claim starts DETAILS_CONFIRMED with a contact phone'
            USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
      END IF;
      IF NEW.drop_id IS DISTINCT FROM OLD.drop_id OR NEW.recipient_name IS DISTINCT FROM OLD.recipient_name
         OR NEW.round_started_at < OLD.round_started_at
         OR (OLD.finished_at IS NOT NULL AND NEW.finished_at IS DISTINCT FROM OLD.finished_at)
         OR (OLD.delivered_at IS NOT NULL AND NEW.delivered_at IS DISTINCT FROM OLD.delivered_at)
         OR (OLD.proof IS NOT NULL AND NEW.proof IS DISTINCT FROM OLD.proof)
         OR (OLD.contact_purged_at IS NOT NULL AND NEW.contact_purged_at IS DISTINCT FROM OLD.contact_purged_at)
      THEN
        RAISE EXCEPTION 'this prize claim column never changes' USING ERRCODE = 'check_violation';
      END IF;
      -- the end of a claim is now (the 90-day purge counts from it): never a time the app picked
      IF (OLD.finished_at IS NULL AND NEW.finished_at IS NOT NULL
          AND NEW.finished_at NOT BETWEEN transaction_timestamp() - interval '1 second' AND clock_timestamp())
         OR (OLD.delivered_at IS NULL AND NEW.delivered_at IS NOT NULL
          AND NEW.delivered_at NOT BETWEEN transaction_timestamp() - interval '1 second' AND clock_timestamp())
      THEN
        RAISE EXCEPTION 'a claim ends at the database clock' USING ERRCODE = 'check_violation';
      END IF;
      IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
           (OLD.status = 'DETAILS_CONFIRMED' AND NEW.status IN ('CALLING','UNREACHABLE','FORFEITED'))
        OR (OLD.status = 'CALLING'
            AND NEW.status IN ('CALLBACK_REQUESTED','UNREACHABLE','DELIVERY_AGREED','FORFEITED'))
        OR (OLD.status = 'CALLBACK_REQUESTED' AND NEW.status IN ('CALLING','UNREACHABLE','FORFEITED'))
        OR (OLD.status = 'UNREACHABLE' AND NEW.status IN ('CALLBACK_REQUESTED','CALLING','FORFEITED'))
        OR (OLD.status = 'DELIVERY_AGREED' AND NEW.status IN ('OUT_FOR_DELIVERY','FORFEITED'))
        OR (OLD.status = 'OUT_FOR_DELIVERY' AND NEW.status IN ('DELIVERY_AGREED','DELIVERED','FORFEITED')))
      THEN
        RAISE EXCEPTION 'prize claim status % -> % is not a claim transition', OLD.status, NEW.status
          USING ERRCODE = 'check_violation';
      END IF;
      IF OLD.status IN ('DELIVERED','FORFEITED') THEN
        -- an ended claim changes only by the purge: the phone goes, and the slot keeps its time without the place
        IF NEW.contact_purged_at IS NOT DISTINCT FROM OLD.contact_purged_at
           OR NEW.status IS DISTINCT FROM OLD.status
           OR (NEW.agreed_slot IS DISTINCT FROM OLD.agreed_slot
               AND NEW.agreed_slot IS DISTINCT FROM OLD.agreed_slot || '{{"place": null}}'::jsonb) THEN
          RAISE EXCEPTION 'an ended prize claim changes only by the contact purge'
            USING ERRCODE = 'check_violation';
        END IF;
      END IF;
      IF NEW.contact_phone IS DISTINCT FROM OLD.contact_phone THEN
        IF NEW.contact_phone IS NULL THEN
          IF OLD.finished_at IS NULL OR OLD.finished_at > clock_timestamp() - {RETENTION} THEN
            RAISE EXCEPTION 'a contact phone is deleted only 90 days after the claim ended'
              USING ERRCODE = 'check_violation';
          END IF;
        ELSIF OLD.status NOT IN ('DETAILS_CONFIRMED','CALLING','CALLBACK_REQUESTED','UNREACHABLE') THEN
          RAISE EXCEPTION 'the contact phone changes only before a delivery is agreed'
            USING ERRCODE = 'check_violation';
        END IF;
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER prize_claims_guard BEFORE INSERT OR UPDATE ON prize_claims "
    "FOR EACH ROW EXECUTE FUNCTION guard_prize_claim()",
    # plan D16: no real prize ships while the flag is OFF (ADR-009: enforced in the database too)
    "CREATE TRIGGER prize_claims_fulfilment_flag BEFORE UPDATE OF status ON prize_claims FOR EACH ROW "
    "WHEN (NEW.status = 'OUT_FOR_DELIVERY' AND OLD.status IS DISTINCT FROM NEW.status) "
    "EXECUTE FUNCTION require_feature_flag('PRIZE_FULFILLMENT_ENABLED')",
    "CREATE INDEX claim_contact_attempts_drop_idx ON claim_contact_attempts (drop_id, attempted_at)",
    "ALTER TABLE claim_contact_attempts ADD CONSTRAINT claim_contact_attempts_note_length "
    "CHECK (note IS NULL OR length(note) BETWEEN 1 AND 500)",
    # ------------------------------------------------------------------ awards
    "ALTER TABLE awards ADD CONSTRAINT awards_fulfilment_status "
    "CHECK (fulfilment_status IN ('UNCLAIMED','CLAIMED','FULFILLED','FORFEITED'))",
    """
    CREATE FUNCTION guard_award() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NEW.drop_id IS DISTINCT FROM OLD.drop_id OR NEW.winner_user_id IS DISTINCT FROM OLD.winner_user_id
         OR NEW.winning_bid_id IS DISTINCT FROM OLD.winning_bid_id OR NEW.closed_at IS DISTINCT FROM OLD.closed_at
         OR NEW.claim_deadline IS DISTINCT FROM OLD.claim_deadline THEN
        RAISE EXCEPTION 'an award never changes its winner, bid or deadline' USING ERRCODE = 'check_violation';
      END IF;
      IF NEW.fulfilment_status IS DISTINCT FROM OLD.fulfilment_status AND NOT (
           (OLD.fulfilment_status = 'UNCLAIMED' AND NEW.fulfilment_status IN ('CLAIMED','FORFEITED'))
        OR (OLD.fulfilment_status = 'CLAIMED' AND NEW.fulfilment_status IN ('FULFILLED','FORFEITED')))
      THEN
        RAISE EXCEPTION 'award status % -> % is not allowed', OLD.fulfilment_status, NEW.fulfilment_status
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER awards_guard BEFORE UPDATE ON awards FOR EACH ROW EXECUTE FUNCTION guard_award()",
    # ------------------------------------------------------------------ notifications
    f"""
    CREATE TABLE notifications (
      id uuid PRIMARY KEY,
      user_id uuid NOT NULL REFERENCES users,
      drop_id uuid NOT NULL REFERENCES drops,
      kind text NOT NULL CHECK (kind IN ({KINDS})),
      channel text NOT NULL CHECK (channel IN ('PUSH','SMS')),
      ref_id uuid NOT NULL,
      params jsonb NOT NULL CHECK (jsonb_typeof(params) = 'object'),
      marketing boolean NOT NULL,
      status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','SENT','FAILED','SKIPPED','EXPIRED')),
      skip_reason text CHECK (skip_reason IN ({SKIP_REASONS})),
      not_before timestamptz NOT NULL,
      expires_at timestamptz NOT NULL,
      lease_until timestamptz,
      lease_token uuid,
      tries smallint NOT NULL DEFAULT 0 CHECK (tries BETWEEN 0 AND 1000),
      last_error text CHECK (length(last_error) <= 64),
      provider_ref text CHECK (length(provider_ref) <= 200),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      sent_at timestamptz,
      UNIQUE (user_id, kind, channel, ref_id),
      CHECK ((status = 'SKIPPED') = (skip_reason IS NOT NULL)),
      CHECK ((status = 'SENT') = (sent_at IS NOT NULL)),
      CHECK (marketing = (kind = 'NEW_DROP'))
    )
    """,
    "CREATE INDEX notifications_due_idx ON notifications (not_before) WHERE status = 'PENDING'",
    "CREATE INDEX notifications_marketing_idx ON notifications (user_id, created_at) WHERE marketing",
    """
    CREATE FUNCTION guard_notification() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF TG_OP <> 'UPDATE' THEN
        RAISE EXCEPTION 'notification rows are never removed' USING ERRCODE = 'insufficient_privilege';
      END IF;
      IF OLD.status <> 'PENDING'
         OR (NEW.id, NEW.user_id, NEW.drop_id, NEW.kind, NEW.channel, NEW.ref_id, NEW.params, NEW.marketing,
             NEW.expires_at, NEW.created_at)
            IS DISTINCT FROM
            (OLD.id, OLD.user_id, OLD.drop_id, OLD.kind, OLD.channel, OLD.ref_id, OLD.params, OLD.marketing,
             OLD.expires_at, OLD.created_at)
         OR NEW.tries < OLD.tries THEN
        RAISE EXCEPTION 'a notification only moves forward from PENDING' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER notifications_forward_only BEFORE UPDATE OR DELETE ON notifications "
    "FOR EACH ROW EXECUTE FUNCTION guard_notification()",
    f"""
    CREATE TABLE notice_fanouts (
      drop_id uuid NOT NULL REFERENCES drops,
      kind text NOT NULL CHECK (kind IN ({FANOUT_KINDS})),
      done_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (drop_id, kind)
    )
    """,
    """
    CREATE TABLE notification_cursor (
      singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
      outbox_id bigint NOT NULL CHECK (outbox_id >= 0)
    )
    """,
    # An existing database starts after the events already in the outbox (no results for old drops).
    "INSERT INTO notification_cursor (outbox_id) SELECT coalesce(max(id), 0) FROM outbox",
    """
    CREATE FUNCTION guard_notification_cursor() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF TG_OP <> 'UPDATE' OR NEW.outbox_id < OLD.outbox_id THEN
        RAISE EXCEPTION 'the notification cursor only moves forward' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER notification_cursor_forward_only BEFORE UPDATE OR DELETE ON notification_cursor "
    "FOR EACH ROW EXECUTE FUNCTION guard_notification_cursor()",
    "CREATE INDEX outbox_drops_topic_idx ON outbox (id) WHERE topic = 'drops'",
    *(f"REVOKE EXECUTE ON FUNCTION {name}() FROM PUBLIC" for name in FUNCTIONS),
    # ------------------------------------------------------------------ grants
    "REVOKE DELETE ON prize_claims FROM drop_app",
    "REVOKE SELECT ON prize_claims FROM drop_readonly",
    f"GRANT SELECT ({CLAIM_READ_COLUMNS}) ON prize_claims TO drop_readonly",
    "REVOKE SELECT ON claim_contact_attempts FROM drop_readonly",
    f"GRANT SELECT ({ATTEMPT_READ_COLUMNS}) ON claim_contact_attempts TO drop_readonly",
    "REVOKE SELECT ON admin_idempotency_keys FROM drop_readonly",
    f"GRANT SELECT ({ADMIN_KEY_READ_COLUMNS}) ON admin_idempotency_keys TO drop_readonly",
    "REVOKE SELECT (request_hash) ON idempotency_keys FROM drop_readonly",
    "REVOKE ALL ON notifications, notice_fanouts, notification_cursor FROM PUBLIC",
    "GRANT SELECT, INSERT, UPDATE ON notifications TO drop_app",
    "GRANT SELECT, INSERT ON notice_fanouts TO drop_app",
    "GRANT SELECT, UPDATE ON notification_cursor TO drop_app",
    "GRANT SELECT ON notifications, notice_fanouts, notification_cursor TO drop_readonly",
)

DOWNGRADE: tuple[str, ...] = (
    """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.prize_claims WHERE contact_phone IS NULL) THEN
        RAISE EXCEPTION '0011 downgrade: purged claims have no contact phone (0001 requires one)';
      END IF;
    END $$
    """,
    "DROP INDEX IF EXISTS outbox_drops_topic_idx",
    "DROP TABLE IF EXISTS notification_cursor",
    "DROP TABLE IF EXISTS notice_fanouts",
    "DROP TABLE IF EXISTS notifications",
    "DROP FUNCTION IF EXISTS guard_notification_cursor()",
    "DROP FUNCTION IF EXISTS guard_notification()",
    "DROP TRIGGER IF EXISTS awards_guard ON awards",
    "DROP FUNCTION IF EXISTS guard_award()",
    "ALTER TABLE awards DROP CONSTRAINT IF EXISTS awards_fulfilment_status",
    "ALTER TABLE claim_contact_attempts DROP CONSTRAINT IF EXISTS claim_contact_attempts_note_length",
    "DROP INDEX IF EXISTS claim_contact_attempts_drop_idx",
    "DROP TRIGGER IF EXISTS prize_claims_guard ON prize_claims",
    "DROP FUNCTION IF EXISTS guard_prize_claim()",
    "GRANT SELECT (request_hash) ON idempotency_keys TO drop_readonly",
    f"REVOKE SELECT ({ADMIN_KEY_READ_COLUMNS}) ON admin_idempotency_keys FROM drop_readonly",
    "GRANT SELECT ON admin_idempotency_keys TO drop_readonly",
    f"REVOKE SELECT ({ATTEMPT_READ_COLUMNS}) ON claim_contact_attempts FROM drop_readonly",
    "GRANT SELECT ON claim_contact_attempts TO drop_readonly",
    "DROP TRIGGER IF EXISTS prize_claims_fulfilment_flag ON prize_claims",
    f"REVOKE SELECT ({CLAIM_READ_COLUMNS}) ON prize_claims FROM drop_readonly",
    "GRANT SELECT ON prize_claims TO drop_readonly",
    "GRANT DELETE ON prize_claims TO drop_app",
    "ALTER TABLE prize_claims DROP CONSTRAINT IF EXISTS prize_claims_slot_when_agreed, "
    "DROP CONSTRAINT IF EXISTS prize_claims_delivered_has_proof, "
    "DROP CONSTRAINT IF EXISTS prize_claims_finished_iff_final, "
    "DROP CONSTRAINT IF EXISTS prize_claims_purged_after_end, "
    "DROP CONSTRAINT IF EXISTS prize_claims_purged_iff_no_phone, "
    "DROP CONSTRAINT IF EXISTS prize_claims_phone_e164, "
    "DROP CONSTRAINT IF EXISTS prize_claims_name_present",
    "ALTER TABLE prize_claims DROP COLUMN contact_purged_at, DROP COLUMN finished_at, "
    "DROP COLUMN round_started_at, ALTER COLUMN contact_phone SET NOT NULL",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
