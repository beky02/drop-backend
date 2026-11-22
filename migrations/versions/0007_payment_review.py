"""B09 reviews (docs/tasks/B09/review.md): certain reversals, atomic payouts, webhook dedupe, narrower reads.

Revision ID: 0007_payment_review
Revises: 0006_payments
Create Date: 2026-11-22

0006 is committed, so it is never edited (CLAUDE.md): this migration supersedes parts of it.

- **R1** `return_refunds`: `waiting_since` (telebirr said "processing": wait for the notify, never resend),
  the stored answer (applied again instead of calling again after a crash) and `reported_paid_at` (any signed
  word of success, from any source, for good). `guard_refund_write_v2` replaces 0006's guard function: FAILED
  only from SENT, on the first attempt, never once reported paid; REVIEW leaves only to SUCCEEDED; a stored
  failure code is never overwritten; a refund reported paid keeps its order's room used; refund inserts only
  in READ COMMITTED (the room check relies on it, K-11). No reversal of a refund reported paid.
  `topup_orders.refunds_blocked_at`: an order telebirr refused to refund takes no new refund.
- **X5** both or neither, checked at commit: a return refund with its debit, a CREDITED order with its
  credit, an OVER_CAP order with its refund. PAID needs an event that says PAID for that amount. An OVER_CAP
  refund never FAILED.
- **R6** `payment_events` records what the message reported and the body's hash; `webhook_messages` counts
  the stored copies of each distinct signed message and whether it was processed.
- **X3** a settlement item's identity includes the trade number.
- **X11** `idempotency_claims`: a top-up key is bound to its request before telebirr is called.
- **R5, X13** `drop_readonly` (the gateway's role) reads no trade or refund numbers and no stored responses.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0007_payment_review"
down_revision: str | None = "0006_payments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

READONLY_COLUMNS: dict[str, str] = {
    "payment_events": "id, source, signature_valid, merch_order_id, received_at, body_size, body_sha256, "
    "reported_state, reported_amount_santim",
    "topup_orders": "id, user_id, amount_santim, status, refunded_santim, created_at, paid_at, client_key, "
    "request_hash, credit_outcome, paid_event_id, next_check_at, check_count, refunds_blocked_at",
    "return_refunds": "id, kind, return_id, order_id, user_id, amount_santim, status, attempts, next_attempt_at, "
    "failure_code, reversal_entry_id, created_at, finished_at, waiting_since, reported_paid_at, "
    "reported_paid_event_id, answer_event_id, answer_state, answer_code",
    "settlement_items": "id, kind, subject_id, amount_santim, settled_on, created_at",
    "idempotency_keys": "user_id, key, request_hash, status_code, created_at",
}
WHOLE_TABLE_BEFORE = ("topup_orders", "return_refunds", "settlement_items", "idempotency_keys")
EVENT_COLUMNS_0006 = "id, source, signature_valid, merch_order_id, received_at, body_size"
SETTLEMENT_KEY_0006 = "settlement_items_kind_subject_id_settled_on_amount_santim_key"
FUNCTIONS = (
    "guard_refund_write_v2",
    "require_payment_report",
    "require_refund_debit",
    "require_payment_outcome",
    "require_refund_not_paid",
)

UPGRADE: tuple[str, ...] = (
    # ------------------------------------------------------------------ payment_events, webhook dedupe
    "ALTER TABLE payment_events "
    "ADD COLUMN body_sha256 bytea CHECK (octet_length(body_sha256) = 32), "
    "ADD COLUMN reported_state text CHECK (length(reported_state) <= 16), "
    "ADD COLUMN reported_amount_santim bigint CHECK (reported_amount_santim >= 0)",
    """
    CREATE TABLE webhook_messages (
      route text NOT NULL CHECK (route IN ('payment','refund')),
      digest bytea NOT NULL CHECK (octet_length(digest) = 32),   -- of the signed fields, not the bytes
      copies int NOT NULL DEFAULT 1 CHECK (copies BETWEEN 1 AND 3),
      first_event_id uuid NOT NULL REFERENCES payment_events,
      processed_at timestamptz,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (route, digest)
    )
    """,
    # ------------------------------------------------------------------ idempotency claims
    """
    CREATE TABLE idempotency_claims (
      user_id uuid NOT NULL REFERENCES users,
      key text NOT NULL CHECK (length(key) BETWEEN 1 AND 200),
      request_hash bytea NOT NULL CHECK (octet_length(request_hash) = 32),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (user_id, key)
    )
    """,
    # ------------------------------------------------------------------ topup_orders
    "ALTER TABLE topup_orders ADD COLUMN refunds_blocked_at timestamptz",
    "CREATE INDEX topup_orders_returnable_idx ON topup_orders (user_id, paid_at DESC, id DESC) "
    "WHERE status = 'PAID' AND credit_outcome = 'CREDITED' AND refunds_blocked_at IS NULL "
    "AND refunded_santim < amount_santim",
    """
    CREATE FUNCTION require_payment_report() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NOT EXISTS (SELECT 1 FROM public.payment_events e
                     WHERE e.id = NEW.paid_event_id AND e.reported_state = 'PAID'
                       AND e.reported_amount_santim = NEW.amount_santim) THEN
        RAISE EXCEPTION 'the evidence must say PAID for this amount' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    # fires after topup_orders_payment_guard (0006): triggers run in name order
    "CREATE TRIGGER topup_orders_payment_report BEFORE UPDATE ON topup_orders FOR EACH ROW "
    "WHEN (OLD.status <> 'PAID' AND NEW.status = 'PAID') EXECUTE FUNCTION require_payment_report()",
    """
    CREATE FUNCTION require_payment_outcome() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NEW.credit_outcome = 'CREDITED' THEN
        IF NOT EXISTS (SELECT 1 FROM public.ledger_entries l
                       WHERE l.type = 'TOPUP_CREDIT' AND l.ref_id = NEW.id) THEN
          RAISE EXCEPTION 'a credited top-up needs its credit in the same transaction'
            USING ERRCODE = 'check_violation';
        END IF;
      ELSIF NOT EXISTS (SELECT 1 FROM public.return_refunds r
                        WHERE r.order_id = NEW.id AND r.kind = 'OVER_CAP') THEN
        RAISE EXCEPTION 'an over-cap payment needs its refund in the same transaction'
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NULL;
    END $$
    """,
    "CREATE CONSTRAINT TRIGGER topup_orders_outcome_at_commit AFTER UPDATE ON topup_orders "
    "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (OLD.status <> 'PAID' AND NEW.status = 'PAID') "
    "EXECUTE FUNCTION require_payment_outcome()",
    # ------------------------------------------------------------------ return_refunds
    """
    ALTER TABLE return_refunds
      ADD COLUMN waiting_since timestamptz,          -- telebirr is processing it: no resend
      ADD COLUMN reported_paid_at timestamptz,       -- a signed word of success, from any source, for good
      ADD COLUMN reported_paid_event_id uuid REFERENCES payment_events,
      ADD COLUMN answer_event_id uuid REFERENCES payment_events,
      ADD COLUMN answer_state text CHECK (answer_state IN ('SUCCEEDED','FAILED','PENDING')),
      ADD COLUMN answer_code text CHECK (length(answer_code) <= 64),
      ADD CONSTRAINT return_refunds_over_cap_never_failed CHECK (kind = 'RETURN' OR status <> 'FAILED')
    """,
    "CREATE INDEX return_refunds_outgoing_idx ON return_refunds (user_id) "
    "WHERE kind = 'RETURN' AND status <> 'SUCCEEDED' AND reversal_entry_id IS NULL AND reported_paid_at IS NULL",
    "DROP TRIGGER return_refunds_write_guard ON return_refunds",
    """
    CREATE FUNCTION guard_refund_write_v2() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    DECLARE
      v_user uuid;
      v_status text;
      v_outcome text;
      v_amount bigint;
      v_blocked timestamptz;
      v_taken numeric;
    BEGIN
      IF TG_OP = 'INSERT' THEN
        IF pg_catalog.current_setting('transaction_isolation') <> 'read committed' THEN
          RAISE EXCEPTION 'refunds are inserted in READ COMMITTED only' USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.status <> 'QUEUED' OR NEW.attempts <> 0 OR NEW.reversal_entry_id IS NOT NULL
           OR NEW.waiting_since IS NOT NULL OR NEW.reported_paid_at IS NOT NULL
           OR NEW.answer_event_id IS NOT NULL OR NEW.failure_code IS NOT NULL THEN
          RAISE EXCEPTION 'a refund starts QUEUED' USING ERRCODE = 'check_violation';
        END IF;
        -- the lock makes the sum below see every other refund of this order (READ COMMITTED: checked above)
        SELECT o.user_id, o.status, o.credit_outcome, o.amount_santim, o.refunds_blocked_at
          INTO v_user, v_status, v_outcome, v_amount, v_blocked
          FROM public.topup_orders o WHERE o.id = NEW.order_id FOR NO KEY UPDATE;
        IF v_user IS DISTINCT FROM NEW.user_id OR v_status IS DISTINCT FROM 'PAID'
           OR v_outcome IS DISTINCT FROM (CASE NEW.kind WHEN 'RETURN' THEN 'CREDITED' ELSE 'OVER_CAP' END)
           OR (NEW.kind = 'OVER_CAP' AND NEW.amount_santim <> v_amount)
           OR (NEW.kind = 'RETURN' AND v_blocked IS NOT NULL)
           OR (NEW.kind = 'RETURN' AND NOT EXISTS (
                 SELECT 1 FROM public.wallet_returns w WHERE w.id = NEW.return_id AND w.user_id = NEW.user_id))
        THEN
          RAISE EXCEPTION 'a refund needs a paid topup order of this user that fits its kind'
            USING ERRCODE = 'check_violation';
        END IF;
        SELECT coalesce(sum(r.amount_santim), 0) INTO v_taken
          FROM public.return_refunds r
          WHERE r.order_id = NEW.order_id AND (r.status <> 'FAILED' OR r.reported_paid_at IS NOT NULL);
        IF v_taken + NEW.amount_santim > v_amount THEN
          RAISE EXCEPTION 'refund is more than the top-up has left' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
      END IF;

      IF NEW.id <> OLD.id OR NEW.kind <> OLD.kind OR NEW.return_id IS DISTINCT FROM OLD.return_id
         OR NEW.order_id <> OLD.order_id OR NEW.user_id <> OLD.user_id OR NEW.amount_santim <> OLD.amount_santim
         OR NEW.created_at <> OLD.created_at OR NEW.attempts < OLD.attempts
         OR NOT (CASE OLD.status
               WHEN 'QUEUED' THEN NEW.status IN ('QUEUED','SENT')
               WHEN 'SENT' THEN NEW.status IN ('SENT','SUCCEEDED','FAILED','REVIEW')
               WHEN 'REVIEW' THEN NEW.status IN ('REVIEW','SUCCEEDED')
               ELSE NEW.status = OLD.status END)
         OR (OLD.status = 'SENT' AND NEW.status = 'FAILED'
             AND (OLD.attempts <> 1 OR NEW.attempts <> 1
                  OR OLD.reported_paid_at IS NOT NULL OR NEW.reported_paid_at IS NOT NULL))
         OR (OLD.status = 'REVIEW' AND NEW.attempts <> OLD.attempts)
         OR (OLD.failure_code IS NOT NULL AND NEW.failure_code IS DISTINCT FROM OLD.failure_code)
         OR (OLD.reported_paid_at IS NOT NULL
             AND (NEW.reported_paid_at IS DISTINCT FROM OLD.reported_paid_at
                  OR NEW.reported_paid_event_id IS DISTINCT FROM OLD.reported_paid_event_id))
         OR (OLD.status IN ('SUCCEEDED','FAILED') AND (
               NEW.attempts <> OLD.attempts
               OR NEW.finished_at IS DISTINCT FROM OLD.finished_at
               OR NEW.failure_code IS DISTINCT FROM OLD.failure_code
               OR NEW.telebirr_refund_no IS DISTINCT FROM OLD.telebirr_refund_no
               OR NEW.answer_event_id IS DISTINCT FROM OLD.answer_event_id))
         OR (OLD.reversal_entry_id IS NOT NULL AND NEW.reversal_entry_id IS DISTINCT FROM OLD.reversal_entry_id)
      THEN
        RAISE EXCEPTION 'refund % may only move forward', OLD.id USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER return_refunds_write_guard BEFORE INSERT OR UPDATE ON return_refunds FOR EACH ROW "
    "EXECUTE FUNCTION guard_refund_write_v2()",
    """
    CREATE FUNCTION require_refund_debit() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NOT EXISTS (SELECT 1 FROM public.ledger_entries d
                     WHERE d.type = 'RETURN_TO_TELEBIRR_DEBIT' AND d.ref_id = NEW.id) THEN
        RAISE EXCEPTION 'a return refund needs its debit in the same transaction'
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NULL;
    END $$
    """,
    "CREATE CONSTRAINT TRIGGER return_refunds_debit_at_commit AFTER INSERT ON return_refunds "
    "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.kind = 'RETURN') "
    "EXECUTE FUNCTION require_refund_debit()",
    """
    CREATE FUNCTION require_refund_not_paid() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.return_refunds r
                 WHERE r.id = NEW.ref_id AND r.reported_paid_at IS NOT NULL) THEN
        RAISE EXCEPTION 'no RETURN_REVERSAL of a refund telebirr reported paid' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    # fires after ledger_entries_return_link (0006): triggers run in name order
    "CREATE TRIGGER ledger_entries_return_not_paid BEFORE INSERT ON ledger_entries FOR EACH ROW "
    "WHEN (NEW.type = 'RETURN_REVERSAL') EXECUTE FUNCTION require_refund_not_paid()",
    # ------------------------------------------------------------------ settlement
    f"ALTER TABLE settlement_items DROP CONSTRAINT {SETTLEMENT_KEY_0006}",
    "CREATE UNIQUE INDEX settlement_items_movement_uq ON settlement_items "
    "(kind, subject_id, settled_on, amount_santim, (coalesce(trade_no, '')))",
    # ------------------------------------------------------------------ grants
    "REVOKE ALL ON webhook_messages FROM PUBLIC",
    "REVOKE ALL ON idempotency_claims FROM PUBLIC",
    "GRANT SELECT ON webhook_messages, idempotency_claims TO drop_readonly",
    "GRANT SELECT, INSERT, UPDATE ON webhook_messages TO drop_app",
    "GRANT SELECT, INSERT ON idempotency_claims TO drop_app",
    "CREATE TRIGGER idempotency_claims_append_only BEFORE UPDATE OR DELETE ON idempotency_claims "
    "FOR EACH ROW EXECUTE FUNCTION forbid_mutation()",
    "CREATE TRIGGER idempotency_claims_no_truncate BEFORE TRUNCATE ON idempotency_claims "
    "FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation()",
    *(f"REVOKE SELECT ON {table} FROM drop_readonly" for table in READONLY_COLUMNS),
    *(
        f"GRANT SELECT ({columns}) ON {table} TO drop_readonly"
        for table, columns in READONLY_COLUMNS.items()
    ),
    *(f"REVOKE EXECUTE ON FUNCTION {name}() FROM PUBLIC" for name in FUNCTIONS),
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for table in READONLY_COLUMNS:
        op.execute(f"REVOKE SELECT ON {table} FROM drop_readonly")
    for table in WHOLE_TABLE_BEFORE:
        op.execute(f"GRANT SELECT ON {table} TO drop_readonly")
    op.execute(f"GRANT SELECT ({EVENT_COLUMNS_0006}) ON payment_events TO drop_readonly")

    op.execute("DROP INDEX IF EXISTS settlement_items_movement_uq")
    op.execute(
        f"ALTER TABLE settlement_items ADD CONSTRAINT {SETTLEMENT_KEY_0006} "
        "UNIQUE (kind, subject_id, settled_on, amount_santim)"
    )
    op.execute("DROP TRIGGER IF EXISTS ledger_entries_return_not_paid ON ledger_entries")
    op.execute("DROP TRIGGER IF EXISTS return_refunds_debit_at_commit ON return_refunds")
    op.execute("DROP TRIGGER IF EXISTS return_refunds_write_guard ON return_refunds")
    op.execute(
        "CREATE TRIGGER return_refunds_write_guard BEFORE INSERT OR UPDATE ON return_refunds FOR EACH ROW "
        "EXECUTE FUNCTION guard_return_refund_write()"
    )
    op.execute("DROP TRIGGER IF EXISTS topup_orders_outcome_at_commit ON topup_orders")
    op.execute("DROP TRIGGER IF EXISTS topup_orders_payment_report ON topup_orders")
    for name in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {name}()")
    op.execute("DROP INDEX IF EXISTS return_refunds_outgoing_idx")
    op.execute("ALTER TABLE return_refunds DROP CONSTRAINT IF EXISTS return_refunds_over_cap_never_failed")
    for col in (
        "answer_code",
        "answer_state",
        "answer_event_id",
        "reported_paid_event_id",
        "reported_paid_at",
        "waiting_since",
    ):
        op.execute(f"ALTER TABLE return_refunds DROP COLUMN IF EXISTS {col}")
    op.execute("DROP INDEX IF EXISTS topup_orders_returnable_idx")
    op.execute("ALTER TABLE topup_orders DROP COLUMN IF EXISTS refunds_blocked_at")
    op.execute("DROP TABLE IF EXISTS idempotency_claims")
    op.execute("DROP TABLE IF EXISTS webhook_messages")
    op.execute(
        "ALTER TABLE payment_events DROP COLUMN IF EXISTS reported_amount_santim, "
        "DROP COLUMN IF EXISTS reported_state, DROP COLUMN IF EXISTS body_sha256"
    )
