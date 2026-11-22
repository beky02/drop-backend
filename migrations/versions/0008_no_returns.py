"""B09g: no returns to telebirr; a payment over the cap waits (ADR-016).

Revision ID: 0008_no_returns
Revises: 0007_payment_review
Create Date: 2026-11-22

0006 and 0007 are committed, so they are never edited (CLAUDE.md): this migration retires parts of them.
Nothing is dropped except two triggers for entries that can't exist any more, and the downgrade puts them back.

- The upgrade refuses while any return, refund or over-cap row exists, so it never strands money on record.
- No return ledger entry (`ledger_entries_no_returns`). `wallet_returns` and `return_refunds` stay, empty:
  the app can't write them. No refunded amount and no refund block on an order.
- `topup_orders.credit_outcome` is CREDITED or WAITING. WAITING to CREDITED is the only change after PAID, and
  at commit a CREDITED order has its credit.
- The downgrade refuses while any payment row exists (B09a criterion 7, M2-M3).

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0008_no_returns"
down_revision: str | None = "0007_payment_review"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PAYMENT_TABLES = (
    "payment_events",
    "topup_orders",
    "finance_cases",
    "settlement_items",
    "webhook_messages",
    "idempotency_claims",
    "wallet_returns",
    "return_refunds",
)
RETIRED_TYPES = "'RETURN_TO_TELEBIRR_DEBIT','RETURN_REVERSAL'"
FUNCTIONS = ("guard_topup_order_payment_v2", "require_credit_at_commit")

UPGRADE: tuple[str, ...] = (
    "LOCK TABLE ledger_entries, topup_orders, wallet_returns, return_refunds IN ACCESS EXCLUSIVE MODE",
    """
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM public.return_refunds) OR EXISTS (SELECT 1 FROM public.wallet_returns)
         OR EXISTS (SELECT 1 FROM public.ledger_entries
                    WHERE type IN ('RETURN_TO_TELEBIRR_DEBIT', 'RETURN_REVERSAL'))
         OR EXISTS (SELECT 1 FROM public.topup_orders
                    WHERE refunded_santim <> 0 OR refunds_blocked_at IS NOT NULL OR credit_outcome = 'OVER_CAP')
      THEN
        RAISE EXCEPTION 'cannot remove returns while return or refund rows exist: finance settles them first'
          USING ERRCODE = 'restrict_violation';
      END IF;
    END $$
    """,
    # ------------------------------------------------------------------ no money out
    "ALTER TABLE ledger_entries ADD CONSTRAINT ledger_entries_no_returns "
    f"CHECK (type NOT IN ({RETIRED_TYPES}))",
    "DROP TRIGGER ledger_entries_return_link ON ledger_entries",
    "DROP TRIGGER ledger_entries_return_not_paid ON ledger_entries",
    "REVOKE INSERT ON wallet_returns FROM drop_app",
    "REVOKE INSERT, UPDATE ON return_refunds FROM drop_app",
    "ALTER TABLE topup_orders ADD CONSTRAINT topup_orders_no_money_out "
    "CHECK (refunded_santim = 0 AND refunds_blocked_at IS NULL)",
    # ------------------------------------------------------------------ a payment over the cap waits
    "ALTER TABLE topup_orders DROP CONSTRAINT topup_orders_credit_outcome_check",
    "ALTER TABLE topup_orders ADD CONSTRAINT topup_orders_credit_outcome_check "
    "CHECK (credit_outcome IN ('CREDITED','WAITING'))",
    "CREATE INDEX topup_orders_waiting_idx ON topup_orders (user_id, paid_at, id) "
    "WHERE credit_outcome = 'WAITING'",
    "CREATE INDEX topup_orders_open_idx ON topup_orders (user_id, created_at) WHERE status = 'PENDING'",
    """
    CREATE FUNCTION guard_topup_order_payment_v2() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NEW.client_key IS DISTINCT FROM OLD.client_key OR NEW.request_hash IS DISTINCT FROM OLD.request_hash
         OR (OLD.status = 'PAID' AND (
               NEW.paid_event_id IS DISTINCT FROM OLD.paid_event_id
               OR (NEW.credit_outcome IS DISTINCT FROM OLD.credit_outcome
                   AND NOT (OLD.credit_outcome IS NOT DISTINCT FROM 'WAITING'
                            AND NEW.credit_outcome IS NOT DISTINCT FROM 'CREDITED'))))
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
    "DROP TRIGGER topup_orders_payment_guard ON topup_orders",
    "CREATE TRIGGER topup_orders_payment_guard BEFORE UPDATE ON topup_orders FOR EACH ROW "
    "EXECUTE FUNCTION guard_topup_order_payment_v2()",
    """
    CREATE FUNCTION require_credit_at_commit() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF NOT EXISTS (SELECT 1 FROM public.ledger_entries l
                     WHERE l.type = 'TOPUP_CREDIT' AND l.ref_id = NEW.id) THEN
        RAISE EXCEPTION 'a credited top-up needs its credit in the same transaction'
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NULL;
    END $$
    """,
    "DROP TRIGGER topup_orders_outcome_at_commit ON topup_orders",
    "CREATE CONSTRAINT TRIGGER topup_orders_outcome_at_commit AFTER UPDATE ON topup_orders "
    "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
    "WHEN (NEW.credit_outcome = 'CREDITED' AND OLD.credit_outcome IS DISTINCT FROM 'CREDITED') "
    "EXECUTE FUNCTION require_credit_at_commit()",
    *(f"REVOKE EXECUTE ON FUNCTION {name}() FROM PUBLIC" for name in FUNCTIONS),
)

REFUSE_WITH_DATA = (
    "DO $$ BEGIN IF "
    + " OR ".join(f"EXISTS (SELECT 1 FROM public.{table})" for table in PAYMENT_TABLES)
    + " THEN RAISE EXCEPTION 'cannot downgrade past 0008 while payment rows exist' "
    "USING ERRCODE = 'restrict_violation'; END IF; END $$"
)

DOWNGRADE: tuple[str, ...] = (
    f"LOCK TABLE ledger_entries, {', '.join(PAYMENT_TABLES)} IN ACCESS EXCLUSIVE MODE",
    REFUSE_WITH_DATA,  # first: each migration is one transaction, so nothing below has run
    "DROP TRIGGER topup_orders_outcome_at_commit ON topup_orders",
    "CREATE CONSTRAINT TRIGGER topup_orders_outcome_at_commit AFTER UPDATE ON topup_orders "
    "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (OLD.status <> 'PAID' AND NEW.status = 'PAID') "
    "EXECUTE FUNCTION require_payment_outcome()",
    "DROP TRIGGER topup_orders_payment_guard ON topup_orders",
    "CREATE TRIGGER topup_orders_payment_guard BEFORE UPDATE ON topup_orders FOR EACH ROW "
    "EXECUTE FUNCTION guard_topup_order_payment()",
    *(f"DROP FUNCTION {name}()" for name in FUNCTIONS),
    "DROP INDEX topup_orders_open_idx",
    "DROP INDEX topup_orders_waiting_idx",
    "ALTER TABLE topup_orders DROP CONSTRAINT topup_orders_credit_outcome_check",
    "ALTER TABLE topup_orders ADD CONSTRAINT topup_orders_credit_outcome_check "
    "CHECK (credit_outcome IN ('CREDITED','OVER_CAP'))",
    "ALTER TABLE topup_orders DROP CONSTRAINT topup_orders_no_money_out",
    "GRANT INSERT ON wallet_returns TO drop_app",
    "GRANT INSERT, UPDATE ON return_refunds TO drop_app",
    "CREATE TRIGGER ledger_entries_return_not_paid BEFORE INSERT ON ledger_entries FOR EACH ROW "
    "WHEN (NEW.type = 'RETURN_REVERSAL') EXECUTE FUNCTION require_refund_not_paid()",
    "CREATE TRIGGER ledger_entries_return_link BEFORE INSERT ON ledger_entries FOR EACH ROW "
    "WHEN (NEW.type IN ('RETURN_TO_TELEBIRR_DEBIT','RETURN_REVERSAL')) EXECUTE FUNCTION require_return_refund()",
    "ALTER TABLE ledger_entries DROP CONSTRAINT ledger_entries_no_returns",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
