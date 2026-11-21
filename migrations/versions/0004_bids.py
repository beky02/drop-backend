"""B06: the stored answer of a bid attempt, free-token bids gated in the DB, attempts by drop.

Revision ID: 0004_bids
Revises: 0003_drops_products_admin
Create Date: 2026-11-21

- `bid_attempts` gets `request_hash`, `status_code` and `response_json` (B06 plan D1/D3). A bid's first
  decision is final: a retry with the same Idempotency-Key returns exactly the stored status and body (the
  `lateByMs` of a TOO_LATE, the balance of a token bid), and the request hash tells a retry from a key
  reused for another request. All three are set together (the app always writes them; rows from before 0004
  have none). The table stays append-only.
- `bids_free_token_flag` (B06 plan D5, ADR-009 amendment): a FREE_TOKEN bid needs `FREE_TOKENS_ENABLED`,
  using the 0002 `require_feature_flag()` trigger function, so switching the flag OFF stops token bids at
  once, as it stops paid ones. BALANCE bids are already gated: they need a `BID_DEBIT`, which 0002 gates on
  `PAID_BIDDING_ENABLED`.
- `bid_attempts (drop_id, decided_at)`: rejections per drop (support lookups, B12 dashboards).

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0004_bids"
down_revision: str | None = "0003_drops_products_admin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE: tuple[str, ...] = (
    "ALTER TABLE bid_attempts ADD COLUMN request_hash bytea CHECK (octet_length(request_hash) = 32)",
    "ALTER TABLE bid_attempts ADD COLUMN status_code smallint CHECK (status_code BETWEEN 200 AND 599)",
    "ALTER TABLE bid_attempts ADD COLUMN response_json jsonb",
    "ALTER TABLE bid_attempts ADD CONSTRAINT bid_attempts_stored_answer CHECK ("
    "(request_hash IS NULL) = (status_code IS NULL) AND (status_code IS NULL) = (response_json IS NULL))",
    # an accepted attempt answered 201, a rejected one 409 (only bid decisions are recorded: plan D2)
    "ALTER TABLE bid_attempts ADD CONSTRAINT bid_attempts_status_matches_outcome CHECK ("
    "status_code IS NULL OR (outcome = 'ACCEPTED') = (status_code = 201))",
    "CREATE INDEX bid_attempts_drop_decided_idx ON bid_attempts (drop_id, decided_at)",
    "CREATE TRIGGER bids_free_token_flag BEFORE INSERT ON bids FOR EACH ROW "
    "WHEN (NEW.paid_with = 'FREE_TOKEN') EXECUTE FUNCTION require_feature_flag('FREE_TOKENS_ENABLED')",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS bids_free_token_flag ON bids")
    op.execute("DROP INDEX IF EXISTS bid_attempts_drop_decided_idx")
    op.execute("ALTER TABLE bid_attempts DROP CONSTRAINT IF EXISTS bid_attempts_status_matches_outcome")
    op.execute("ALTER TABLE bid_attempts DROP CONSTRAINT IF EXISTS bid_attempts_stored_answer")
    for col in ("response_json", "status_code", "request_hash"):
        op.execute(f"ALTER TABLE bid_attempts DROP COLUMN IF EXISTS {col}")
