"""B09: telebirr payments: top-up settlement, returns as refunds of top-ups, finance cases, settlement items.

Revision ID: 0006_payments
Revises: 0005_engine_approvals
Create Date: 2026-11-22

- `topup_orders` (plan D1, D2, D12): the client's Idempotency-Key of the create (one order per key), when
  reconciliation asks telebirr next, the `payment_events` row that proves a payment and what became of the
  money (`CREDITED`, or `OVER_CAP`: refunded to telebirr, never credited). `guard_topup_order_insert`: an
  order starts PENDING with nothing paid or refunded. `guard_topup_order_payment`: → PAID needs a verified
  event of that order (a notify or a query answer) and the outcome, and these facts are frozen.
- `payment_events` (plan D11, D17): `raw_bytes` keeps the exact body (`jsonb` can't hold every forgery), and
  `drop_readonly` (the gateway's role) reads every column except the two bodies.
- `wallet_returns` (insert-only) and `return_refunds`: one refund per top-up a return uses, or the refund of
  an over-cap payment. A refund's id is its request id at telebirr. `guard_return_refund_write`: it names a
  credited (or over-cap) order of the same user, the refunds not FAILED never pass the order's amount (the
  order row is locked for the sum), and it only moves forward. SUCCEEDED and FAILED are final; a FAILED one
  may still get its `reversal_entry_id`, once (a reversal can wait for room under the ceiling, plan D23).
- Ledger guards, never flag-gated (ADR-009): a TOPUP_CREDIT only for a CREDITED order; a return debit only
  for its QUEUED refund (same id, user, amount; one per refund); a RETURN_REVERSAL only for that refund once
  it FAILED.
- `finance_cases` (plan D19) and `settlement_items` (plan D20): append-only.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0006_payments"
down_revision: str | None = "0005_engine_approvals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APPEND_ONLY = ("wallet_returns", "finance_cases", "settlement_items")
TOPUP_COLUMNS = ("client_key", "request_hash", "credit_outcome", "paid_event_id", "next_check_at", "check_count")
READONLY_EVENT_COLUMNS = "id, source, signature_valid, merch_order_id, received_at, body_size"

UPGRADE: tuple[str, ...] = (
    # ------------------------------------------------------------------ payment_events
    "ALTER TABLE payment_events ADD COLUMN raw_bytes bytea, "
    "ADD COLUMN body_size int CHECK (body_size >= 0)",
    "REVOKE SELECT ON payment_events FROM drop_readonly",
    f"GRANT SELECT ({READONLY_EVENT_COLUMNS}) ON payment_events TO drop_readonly",
    # ------------------------------------------------------------------ topup_orders
    """
    ALTER TABLE topup_orders
      ADD COLUMN client_key text CHECK (length(client_key) BETWEEN 1 AND 200),
      ADD COLUMN request_hash bytea CHECK (octet_length(request_hash) = 32),
      ADD COLUMN credit_outcome text CHECK (credit_outcome IN ('CREDITED','OVER_CAP')),
      ADD COLUMN paid_event_id uuid REFERENCES payment_events,
      ADD COLUMN next_check_at timestamptz,          -- NULL: reconciliation has nothing to ask
      ADD COLUMN check_count int NOT NULL DEFAULT 0 CHECK (check_count >= 0),
      ADD CONSTRAINT topup_orders_key_with_hash CHECK ((client_key IS NULL) = (request_hash IS NULL)),
      ADD CONSTRAINT topup_orders_outcome_when_paid CHECK (credit_outcome IS NULL OR status = 'PAID')
    """,
    "CREATE UNIQUE INDEX topup_orders_user_client_key_uq ON topup_orders (user_id, client_key)",
    "CREATE INDEX topup_orders_due_idx ON topup_orders (next_check_at) "
    "WHERE next_check_at IS NOT NULL AND status <> 'PAID'",
    """
    CREATE FUNCTION guard_topup_order_insert() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NEW.status <> 'PENDING' OR NEW.refunded_santim <> 0 OR NEW.paid_at IS NOT NULL
         OR NEW.paid_event_id IS NOT NULL OR NEW.credit_outcome IS NOT NULL OR NEW.telebirr_trade_no IS NOT NULL
      THEN
        RAISE EXCEPTION 'a topup order starts PENDING, unpaid and unrefunded' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER topup_orders_insert_guard BEFORE INSERT ON topup_orders FOR EACH ROW "
    "EXECUTE FUNCTION guard_topup_order_insert()",
    """
    CREATE FUNCTION guard_topup_order_payment() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NEW.client_key IS DISTINCT FROM OLD.client_key OR NEW.request_hash IS DISTINCT FROM OLD.request_hash
         OR (OLD.status = 'PAID' AND (NEW.paid_event_id IS DISTINCT FROM OLD.paid_event_id
                                      OR NEW.credit_outcome IS DISTINCT FROM OLD.credit_outcome))
      THEN
        RAISE EXCEPTION 'what topup order % was created and paid with is frozen', OLD.id
          USING ERRCODE = 'check_violation';
      END IF;
      IF OLD.status <> 'PAID' AND NEW.status = 'PAID' AND (
           NEW.paid_at IS NULL OR NEW.credit_outcome IS NULL OR NOT EXISTS (
             SELECT 1 FROM public.payment_events e
             WHERE e.id = NEW.paid_event_id AND e.merch_order_id = NEW.id AND e.signature_valid
               AND e.source IN ('notify.payment', 'query')))
      THEN
        RAISE EXCEPTION 'PAID needs the verified telebirr event of this order and its outcome'
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER topup_orders_payment_guard BEFORE UPDATE ON topup_orders FOR EACH ROW "
    "EXECUTE FUNCTION guard_topup_order_payment()",
    # ------------------------------------------------------------------ returns and refunds
    """
    CREATE TABLE wallet_returns (
      id uuid PRIMARY KEY,
      user_id uuid NOT NULL REFERENCES users,
      amount_santim bigint NOT NULL CHECK (amount_santim > 0),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp()
    )
    """,
    """
    CREATE TABLE return_refunds (
      id uuid PRIMARY KEY,                             -- the refund request id at telebirr
      kind text NOT NULL CHECK (kind IN ('RETURN','OVER_CAP')),
      return_id uuid REFERENCES wallet_returns,
      order_id uuid NOT NULL REFERENCES topup_orders,
      user_id uuid NOT NULL REFERENCES users,
      amount_santim bigint NOT NULL CHECK (amount_santim > 0),
      status text NOT NULL DEFAULT 'QUEUED' CHECK (status IN ('QUEUED','SENT','SUCCEEDED','FAILED','REVIEW')),
      attempts int NOT NULL DEFAULT 0 CHECK (attempts >= 0),
      next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),   -- also the lease of the attempt out
      telebirr_refund_no text,
      failure_code text CHECK (length(failure_code) <= 64),
      reversal_entry_id uuid UNIQUE REFERENCES ledger_entries,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      finished_at timestamptz,
      UNIQUE (return_id, order_id),
      CHECK ((kind = 'RETURN') = (return_id IS NOT NULL)),
      CHECK (reversal_entry_id IS NULL OR (kind = 'RETURN' AND status = 'FAILED'))
    )
    """,
    "CREATE INDEX return_refunds_order_idx ON return_refunds (order_id)",
    "CREATE INDEX return_refunds_due_idx ON return_refunds (next_attempt_at) "
    "WHERE status IN ('QUEUED','SENT')",
    "CREATE INDEX return_refunds_unreversed_idx ON return_refunds (id) "
    "WHERE kind = 'RETURN' AND status = 'FAILED' AND reversal_entry_id IS NULL",
    "CREATE UNIQUE INDEX return_refunds_one_over_cap_uq ON return_refunds (order_id) WHERE kind = 'OVER_CAP'",
    """
    CREATE FUNCTION guard_return_refund_write() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    DECLARE
      v_user uuid;
      v_status text;
      v_outcome text;
      v_amount bigint;
      v_taken numeric;
    BEGIN
      IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'QUEUED' OR NEW.attempts <> 0 OR NEW.reversal_entry_id IS NOT NULL THEN
          RAISE EXCEPTION 'a refund starts QUEUED' USING ERRCODE = 'check_violation';
        END IF;
        -- the lock makes the sum below see every other refund of this order
        SELECT o.user_id, o.status, o.credit_outcome, o.amount_santim INTO v_user, v_status, v_outcome, v_amount
          FROM public.topup_orders o WHERE o.id = NEW.order_id FOR NO KEY UPDATE;
        IF v_user IS DISTINCT FROM NEW.user_id OR v_status IS DISTINCT FROM 'PAID'
           OR v_outcome IS DISTINCT FROM (CASE NEW.kind WHEN 'RETURN' THEN 'CREDITED' ELSE 'OVER_CAP' END)
           OR (NEW.kind = 'OVER_CAP' AND NEW.amount_santim <> v_amount)
           OR (NEW.kind = 'RETURN' AND NOT EXISTS (
                 SELECT 1 FROM public.wallet_returns w WHERE w.id = NEW.return_id AND w.user_id = NEW.user_id))
        THEN
          RAISE EXCEPTION 'a refund needs a paid topup order of this user that fits its kind'
            USING ERRCODE = 'check_violation';
        END IF;
        SELECT coalesce(sum(r.amount_santim), 0) INTO v_taken
          FROM public.return_refunds r WHERE r.order_id = NEW.order_id AND r.status <> 'FAILED';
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
               WHEN 'REVIEW' THEN NEW.status IN ('REVIEW','SUCCEEDED','FAILED')
               ELSE NEW.status = OLD.status END)
         OR (OLD.status IN ('SUCCEEDED','FAILED') AND (
               NEW.attempts <> OLD.attempts
               OR NEW.finished_at IS DISTINCT FROM OLD.finished_at
               OR NEW.failure_code IS DISTINCT FROM OLD.failure_code
               OR NEW.telebirr_refund_no IS DISTINCT FROM OLD.telebirr_refund_no))
         OR (OLD.reversal_entry_id IS NOT NULL AND NEW.reversal_entry_id IS DISTINCT FROM OLD.reversal_entry_id)
      THEN
        RAISE EXCEPTION 'refund % may only move forward', OLD.id USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER return_refunds_write_guard BEFORE INSERT OR UPDATE ON return_refunds FOR EACH ROW "
    "EXECUTE FUNCTION guard_return_refund_write()",
    # ------------------------------------------------------------------ ledger
    """
    CREATE FUNCTION require_credited_topup_order() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NOT EXISTS (SELECT 1 FROM public.topup_orders o
                     WHERE o.id = NEW.ref_id AND o.credit_outcome = 'CREDITED') THEN
        RAISE EXCEPTION 'TOPUP_CREDIT needs a credited order, not one refunded over the cap'
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER ledger_entries_topup_credit_outcome BEFORE INSERT ON ledger_entries FOR EACH ROW "
    "WHEN (NEW.type = 'TOPUP_CREDIT') EXECUTE FUNCTION require_credited_topup_order()",
    """
    CREATE FUNCTION require_return_refund() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NEW.type = 'RETURN_TO_TELEBIRR_DEBIT' THEN
        IF NOT EXISTS (SELECT 1 FROM public.return_refunds r
                       WHERE r.id = NEW.ref_id AND r.kind = 'RETURN' AND r.status = 'QUEUED'
                         AND r.user_id = NEW.user_id AND r.amount_santim = -NEW.amount_santim) THEN
          RAISE EXCEPTION 'RETURN_TO_TELEBIRR_DEBIT needs its queued refund' USING ERRCODE = 'check_violation';
        END IF;
      ELSIF NOT EXISTS (
          SELECT 1 FROM public.return_refunds r
          JOIN public.ledger_entries d ON d.id = NEW.reverses_entry_id AND d.ref_id = r.id
          WHERE r.id = NEW.ref_id AND r.kind = 'RETURN' AND r.status = 'FAILED'
            AND r.user_id = NEW.user_id AND r.amount_santim = NEW.amount_santim) THEN
        RAISE EXCEPTION 'RETURN_REVERSAL needs its failed refund' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER ledger_entries_return_link BEFORE INSERT ON ledger_entries FOR EACH ROW "
    "WHEN (NEW.type IN ('RETURN_TO_TELEBIRR_DEBIT','RETURN_REVERSAL')) EXECUTE FUNCTION require_return_refund()",
    "CREATE UNIQUE INDEX ledger_entries_one_debit_per_refund_uq ON ledger_entries (ref_id) "
    "WHERE type = 'RETURN_TO_TELEBIRR_DEBIT'",
    # ------------------------------------------------------------------ finance cases, settlement
    """
    CREATE TABLE finance_cases (
      id uuid PRIMARY KEY,
      kind text NOT NULL CHECK (kind ~ '^[A-Z][A-Z_]{2,63}$'),
      subject_id uuid NOT NULL,                        -- an order, a refund, or the id telebirr named
      user_id uuid REFERENCES users,
      amount_santim bigint,
      code text CHECK (length(code) <= 64),            -- telebirr's code; never personal data
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE (kind, subject_id)
    )
    """,
    """
    CREATE TABLE settlement_items (
      id uuid PRIMARY KEY,
      kind text NOT NULL CHECK (kind IN ('PAYMENT','REFUND')),
      subject_id uuid NOT NULL,                        -- the order id or the refund request id
      amount_santim bigint NOT NULL CHECK (amount_santim >= 0),
      trade_no text,
      settled_on date NOT NULL,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE (kind, subject_id, settled_on, amount_santim)
    )
    """,
    # ------------------------------------------------------------------ grants
    *(f"REVOKE ALL ON {t} FROM PUBLIC" for t in (*APPEND_ONLY, "return_refunds")),
    *(f"GRANT SELECT ON {t} TO drop_readonly" for t in (*APPEND_ONLY, "return_refunds")),
    *(f"GRANT SELECT, INSERT ON {t} TO drop_app" for t in APPEND_ONLY),
    "GRANT SELECT, INSERT, UPDATE ON return_refunds TO drop_app",
    *(
        f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
        "FOR EACH ROW EXECUTE FUNCTION forbid_mutation()"
        for t in APPEND_ONLY
    ),
    *(
        f"CREATE TRIGGER {t}_no_truncate BEFORE TRUNCATE ON {t} "
        "FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation()"
        for t in APPEND_ONLY
    ),
    *(
        f"REVOKE EXECUTE ON FUNCTION {f}() FROM PUBLIC"
        for f in (
            "guard_topup_order_insert",
            "guard_topup_order_payment",
            "guard_return_refund_write",
            "require_credited_topup_order",
            "require_return_refund",
        )
    ),
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ledger_entries_one_debit_per_refund_uq")
    op.execute("DROP TRIGGER IF EXISTS ledger_entries_return_link ON ledger_entries")
    op.execute("DROP TRIGGER IF EXISTS ledger_entries_topup_credit_outcome ON ledger_entries")
    for table in ("settlement_items", "finance_cases", "return_refunds", "wallet_returns"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("DROP FUNCTION IF EXISTS require_return_refund()")
    op.execute("DROP FUNCTION IF EXISTS require_credited_topup_order()")
    op.execute("DROP FUNCTION IF EXISTS guard_return_refund_write()")
    op.execute("DROP TRIGGER IF EXISTS topup_orders_payment_guard ON topup_orders")
    op.execute("DROP TRIGGER IF EXISTS topup_orders_insert_guard ON topup_orders")
    op.execute("DROP FUNCTION IF EXISTS guard_topup_order_payment()")
    op.execute("DROP FUNCTION IF EXISTS guard_topup_order_insert()")
    op.execute("DROP INDEX IF EXISTS topup_orders_due_idx")
    op.execute("DROP INDEX IF EXISTS topup_orders_user_client_key_uq")
    op.execute("ALTER TABLE topup_orders DROP CONSTRAINT IF EXISTS topup_orders_key_with_hash")
    op.execute("ALTER TABLE topup_orders DROP CONSTRAINT IF EXISTS topup_orders_outcome_when_paid")
    for col in TOPUP_COLUMNS:
        op.execute(f"ALTER TABLE topup_orders DROP COLUMN IF EXISTS {col}")
    op.execute(f"REVOKE SELECT ({READONLY_EVENT_COLUMNS}) ON payment_events FROM drop_readonly")
    op.execute("ALTER TABLE payment_events DROP COLUMN IF EXISTS body_size, DROP COLUMN IF EXISTS raw_bytes")
    op.execute("GRANT SELECT ON payment_events TO drop_readonly")
