"""B09d: webhook dedupe state only moves forward, a copy that reads isn't suppressed, the digests are hidden.

Revision ID: 0010_webhook_hardening
Revises: 0009_reconcile_lease
Create Date: 2026-11-23

0006–0009 are committed, so they are never edited (CLAUDE.md).

- `webhook_messages.parsed_event_id` (S2-9): the first stored copy whose parse reported a state. The payment is
  processed from it, so three malformed copies can't suppress a later one that reads (one more row, at most).
  Backfilled from `first_event_id` where that event reported a state.
- `webhook_messages.refused_at`: a malformed message was flagged (its case opened, a refund's hold taken). Its
  later copies are then answered without a transaction (S2-1).
- **Forward only** (S2-13): `drop_app` may update only `copies`, `processed_at`, `parsed_event_id` and
  `refused_at` (column grants), and `webhook_messages_forward_only` lets `copies` only grow and the three others
  go from NULL to a value once. The rest of a row never changes. No `DELETE` (as before), and no `TRUNCATE`.
- **`drop_readonly`** (S2-12) reads neither unkeyed digest (`webhook_messages.digest`,
  `payment_events.body_sha256`) nor `idempotency_claims`. Nothing it runs needs them.
- The downgrade refuses while a row has `parsed_event_id` or `refused_at` set: that is payment evidence.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0010_webhook_hardening"
down_revision: str | None = "0009_reconcile_lease"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MESSAGE_COLUMNS = "route, copies, first_event_id, processed_at, created_at, parsed_event_id, refused_at"
FUNCTIONS = ("webhook_messages_forward_only",)

UPGRADE: tuple[str, ...] = (
    "ALTER TABLE webhook_messages ADD COLUMN parsed_event_id uuid REFERENCES payment_events, "
    "ADD COLUMN refused_at timestamptz",
    "UPDATE webhook_messages m SET parsed_event_id = m.first_event_id FROM payment_events e "
    "WHERE e.id = m.first_event_id AND e.reported_state IS NOT NULL",
    """
    CREATE FUNCTION webhook_messages_forward_only() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF TG_OP <> 'UPDATE' THEN
        RAISE EXCEPTION 'webhook_messages rows are never removed' USING ERRCODE = 'insufficient_privilege';
      END IF;
      IF NEW.route IS DISTINCT FROM OLD.route OR NEW.digest IS DISTINCT FROM OLD.digest
         OR NEW.first_event_id IS DISTINCT FROM OLD.first_event_id OR NEW.created_at IS DISTINCT FROM OLD.created_at
         OR NEW.copies < OLD.copies
         OR (OLD.processed_at IS NOT NULL AND NEW.processed_at IS DISTINCT FROM OLD.processed_at)
         OR (OLD.parsed_event_id IS NOT NULL AND NEW.parsed_event_id IS DISTINCT FROM OLD.parsed_event_id)
         OR (OLD.refused_at IS NOT NULL AND NEW.refused_at IS DISTINCT FROM OLD.refused_at) THEN
        RAISE EXCEPTION 'webhook dedupe state only moves forward' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER webhook_messages_forward_only BEFORE UPDATE OR DELETE ON webhook_messages "
    "FOR EACH ROW EXECUTE FUNCTION webhook_messages_forward_only()",
    "CREATE TRIGGER webhook_messages_no_truncate BEFORE TRUNCATE ON webhook_messages "
    "FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation()",
    *(f"REVOKE EXECUTE ON FUNCTION {name}() FROM PUBLIC" for name in FUNCTIONS),
    # ------------------------------------------------------------------ grants
    "REVOKE UPDATE ON webhook_messages FROM drop_app",
    "GRANT UPDATE (copies, processed_at, parsed_event_id, refused_at) ON webhook_messages TO drop_app",
    "REVOKE SELECT ON webhook_messages FROM drop_readonly",
    f"GRANT SELECT ({MESSAGE_COLUMNS}) ON webhook_messages TO drop_readonly",
    "REVOKE SELECT (body_sha256) ON payment_events FROM drop_readonly",
    "REVOKE SELECT ON idempotency_claims FROM drop_readonly",
)

DOWNGRADE: tuple[str, ...] = (
    """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.webhook_messages
                 WHERE parsed_event_id IS NOT NULL AND parsed_event_id <> first_event_id OR refused_at IS NOT NULL)
      THEN
        RAISE EXCEPTION '0010 downgrade would lose webhook evidence (parsed_event_id, refused_at)';
      END IF;
    END $$
    """,
    "GRANT SELECT ON idempotency_claims TO drop_readonly",
    "GRANT SELECT (body_sha256) ON payment_events TO drop_readonly",
    f"REVOKE SELECT ({MESSAGE_COLUMNS}) ON webhook_messages FROM drop_readonly",
    "GRANT SELECT ON webhook_messages TO drop_readonly",
    "REVOKE UPDATE (copies, processed_at, parsed_event_id, refused_at) ON webhook_messages FROM drop_app",
    "GRANT UPDATE ON webhook_messages TO drop_app",
    "DROP TRIGGER IF EXISTS webhook_messages_no_truncate ON webhook_messages",
    "DROP TRIGGER IF EXISTS webhook_messages_forward_only ON webhook_messages",
    "DROP FUNCTION IF EXISTS webhook_messages_forward_only()",
    "ALTER TABLE webhook_messages DROP COLUMN refused_at, DROP COLUMN parsed_event_id",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
