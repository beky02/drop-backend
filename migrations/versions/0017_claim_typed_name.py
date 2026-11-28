"""B23d: the claim's typed recipient name (O16; plan D3–D7, D13).

Revision ID: 0017_claim_typed_name
Revises: 0016_no_hard_stop
Create Date: 2026-11-28

0001–0016 are committed, so they are never edited (CLAUDE.md). This changes 0011's rule that a claim's
`recipient_name` never changes, on purpose (plan §8 conflict 4): an account made by phone has no telebirr KYC
name, so its winner types one at the claim and may change it until a delivery is agreed; it is deleted with the
contact phone.

- **`prize_claims` only.** `name_typed` (the name was typed at the claim; false for every existing claim, since
  B16c refused phone accounts), `confirmed_at` (when the details were first confirmed: `Claim.confirmedAt`), and
  `recipient_name` nullable. CHECKs: the name is NULL exactly when a typed name was purged; a typed name is 3–60
  characters (its letters rule is the app's, `core.text_rules.CLAIM_NAME_RULE`: plan D6).
- **`guard_prize_claim()` is redefined** (the same `prize_claims_guard` trigger), with 0011's rules and: a claim
  starts with a name and with `confirmed_at` at the database clock; `name_typed` and `confirmed_at` never change;
  a KYC name never changes; a typed name changes only before a delivery is agreed, and goes (NULL) only in the
  contact purge's own update. The fulfilment-flag trigger and everything 0011 set up for the award table stay as
  they are, and no statement here names a bid table, so `tools/selection.py` (B13d) reaches no perf test.
- **Existing claims' `confirmed_at`** (plan D4) = the earlier of `round_started_at` and the first logged call:
  both are at or after the confirmation and equal to it unless a callback came before the first call. The exact
  time is only in the audit log (a bid-transaction table). Claims exist only in dev and test databases (nothing
  is launched). The backfill's UPDATE runs with `prize_claims_guard` disabled (0011's guard refuses any update of
  an ended claim but the purge), in this transaction, and the trigger is enabled again before it ends.
- **`confirmed_at`'s DEFAULT** is the DB clock to the millisecond, set after the backfill (contract-keeper
  MINOR 3): between this migration and the new server, the old server's INSERT (no `confirmed_at`) still passes
  the guard, so "migrate, then the server" has no window of failed claims. The new server always sets it.
- **Downgrade** refuses (55000) while a typed name was purged (0011 requires a name), then restores 0011's
  function body exactly (checked against `pg_get_functiondef`: `tests/integration/test_b23d_migration.py`) and
  drops the columns and CHECKs. A typed name that is still there stays, as a name that never changes **and is
  then never purged** (0011's purge keeps `recipient_name`; security-privacy NIT 4): after a rollback, purge such
  names by hand or upgrade again before their 90 days end.
- `lock_timeout` 2 s: the ALTERs take `prize_claims` in ACCESS EXCLUSIVE mode; a claim in flight makes the
  migration fail fast instead of queueing every claim read behind it.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0017_claim_typed_name"
down_revision: str | None = "0016_no_hard_stop"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RETENTION = "interval '2160 hours'"  # 90 days of 24 h (core.claims.CONTACT_RETENTION_MS), as 0011
TYPED_NAME_LENGTH = (3, 60)  # core.text_rules.CLAIM_NAME_RULE

GUARD = f"""
    CREATE OR REPLACE FUNCTION guard_prize_claim() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'DETAILS_CONFIRMED' OR NEW.contact_phone IS NULL OR NEW.recipient_name IS NULL
           OR NEW.finished_at IS NOT NULL OR NEW.delivered_at IS NOT NULL OR NEW.proof IS NOT NULL
           OR NEW.agreed_slot IS NOT NULL OR NEW.contact_purged_at IS NOT NULL THEN
          RAISE EXCEPTION 'a prize claim starts DETAILS_CONFIRMED with a name and a contact phone'
            USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.confirmed_at IS NULL
           OR NEW.confirmed_at NOT BETWEEN transaction_timestamp() - interval '1 second' AND clock_timestamp() THEN
          RAISE EXCEPTION 'a claim is confirmed at the database clock' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
      END IF;
      IF NEW.drop_id IS DISTINCT FROM OLD.drop_id OR NEW.name_typed IS DISTINCT FROM OLD.name_typed
         OR NEW.confirmed_at IS DISTINCT FROM OLD.confirmed_at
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
        -- an ended claim changes only by the purge: the phone and a typed name go, and the slot keeps its time
        -- without the place
        IF NEW.contact_purged_at IS NOT DISTINCT FROM OLD.contact_purged_at
           OR NEW.status IS DISTINCT FROM OLD.status
           OR (NEW.agreed_slot IS DISTINCT FROM OLD.agreed_slot
               AND NEW.agreed_slot IS DISTINCT FROM OLD.agreed_slot || '{{"place": null}}'::jsonb) THEN
          RAISE EXCEPTION 'an ended prize claim changes only by the contact purge'
            USING ERRCODE = 'check_violation';
        END IF;
      END IF;
      IF NEW.recipient_name IS DISTINCT FROM OLD.recipient_name THEN
        IF NOT OLD.name_typed THEN
          RAISE EXCEPTION 'a KYC recipient name never changes' USING ERRCODE = 'check_violation';
        ELSIF NEW.recipient_name IS NULL THEN
          IF NEW.contact_purged_at IS NOT DISTINCT FROM OLD.contact_purged_at THEN
            RAISE EXCEPTION 'a typed recipient name is deleted only with the contact phone'
              USING ERRCODE = 'check_violation';
          END IF;
        ELSIF OLD.status NOT IN ('DETAILS_CONFIRMED','CALLING','CALLBACK_REQUESTED','UNREACHABLE') THEN
          RAISE EXCEPTION 'the recipient name changes only before a delivery is agreed'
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
    """

# 0011's body, verbatim (the downgrade restores it; tests/integration/test_b23d_migration.py compares it with
# `pg_get_functiondef` taken before the upgrade)
GUARD_0011 = f"""
    CREATE OR REPLACE FUNCTION guard_prize_claim() RETURNS trigger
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
    """

UPGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    "ALTER TABLE prize_claims ALTER COLUMN recipient_name DROP NOT NULL, "
    "ADD COLUMN name_typed boolean NOT NULL DEFAULT false, ADD COLUMN confirmed_at timestamptz",
    "ALTER TABLE prize_claims DISABLE TRIGGER prize_claims_guard",
    "UPDATE prize_claims c SET confirmed_at = LEAST(c.round_started_at, "
    "(SELECT min(a.attempted_at) FROM claim_contact_attempts a WHERE a.drop_id = c.drop_id))",
    "ALTER TABLE prize_claims ENABLE TRIGGER prize_claims_guard",
    "ALTER TABLE prize_claims ALTER COLUMN confirmed_at SET NOT NULL, "
    "ALTER COLUMN confirmed_at SET DEFAULT date_trunc('milliseconds', clock_timestamp()), "
    "ADD CONSTRAINT prize_claims_name_until_purge "
    "CHECK ((recipient_name IS NULL) = (name_typed AND contact_purged_at IS NOT NULL)), "
    "ADD CONSTRAINT prize_claims_typed_name_length "
    "CHECK (NOT name_typed OR recipient_name IS NULL "
    f"OR length(recipient_name) BETWEEN {TYPED_NAME_LENGTH[0]} AND {TYPED_NAME_LENGTH[1]})",
    GUARD,
)

DOWNGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.prize_claims WHERE recipient_name IS NULL) THEN
        RAISE EXCEPTION '0017 downgrade: a purged typed name is NULL (0011 requires a name)'
          USING ERRCODE = 'object_not_in_prerequisite_state';
      END IF;
    END $$
    """,
    GUARD_0011,
    "ALTER TABLE prize_claims DROP CONSTRAINT IF EXISTS prize_claims_typed_name_length, "
    "DROP CONSTRAINT IF EXISTS prize_claims_name_until_purge",
    "ALTER TABLE prize_claims DROP COLUMN confirmed_at, DROP COLUMN name_typed, "
    "ALTER COLUMN recipient_name SET NOT NULL",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
