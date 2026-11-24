"""B11: published daily roots (append-only) and support cases.

Revision ID: 0012_public_log_support
Revises: 0011_claims_notifications
Create Date: 2026-11-24

0001–0011 are committed, so they are never edited (CLAUDE.md).

- **`daily_roots`** and **`daily_root_drops`** (plan §2.2, D1, D2): one row per published Africa/Addis_Ababa
  day and one per drop in it. A published root never changes: both tables are append-only (`forbid_mutation`
  on UPDATE, DELETE and TRUNCATE, for the owner too) and the app role may only INSERT and SELECT. A drop is in
  at most one day (UNIQUE `drop_id`), and only in the Addis day it ended in (a CHECK). `drop_count` is checked
  against the rows by the nightly invariant (`daily_root_mismatch`), which also recomputes every root.
- **`support_cases`** (plan §2.4, D10, D11): what a user reported, with their own bid receipt ids. Status OPEN
  only until a task handles cases (the app role has no UPDATE or DELETE yet). The message is personal data:
  `drop_readonly` reads every column but `message`.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0012_public_log_support"
down_revision: str | None = "0011_claims_notifications"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APPEND_ONLY = ("daily_roots", "daily_root_drops")
ENDED_STATUSES = "'AWARDED','NO_WINNER','FULFILLED','FORFEITED','CANCELLED'"
CATEGORIES = "'BID','PAYMENT','PRIZE','ACCOUNT','OTHER'"
# drop_readonly reads a case without its message
CASE_READ_COLUMNS = "id, user_id, category, drop_id, bid_ids, status, created_at"

UPGRADE: tuple[str, ...] = (
    # ------------------------------------------------------------------ daily roots
    """
    CREATE TABLE daily_roots (
      day date PRIMARY KEY,
      root_hash bytea NOT NULL CHECK (octet_length(root_hash) = 32),
      drop_count int NOT NULL CHECK (drop_count >= 0),
      published_at timestamptz NOT NULL DEFAULT date_trunc('milliseconds', clock_timestamp())
    )
    """,
    f"""
    CREATE TABLE daily_root_drops (
      day date NOT NULL REFERENCES daily_roots,
      drop_id uuid NOT NULL UNIQUE REFERENCES drops,
      final_hash bytea NOT NULL CHECK (octet_length(final_hash) = 32),
      status text NOT NULL CHECK (status IN ({ENDED_STATUSES})),
      ended_at timestamptz NOT NULL CHECK (ended_at = date_trunc('milliseconds', ended_at)),
      PRIMARY KEY (day, drop_id),
      -- the drop ended inside that Addis day (fixed UTC+03:00; the INTERVAL form: a text '+03:00' is POSIX UTC-3)
      CHECK ((ended_at AT TIME ZONE INTERVAL '+03:00')::date = day)
    )
    """,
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
    # ------------------------------------------------------------------ support cases
    rf"""
    CREATE TABLE support_cases (
      id uuid PRIMARY KEY,
      user_id uuid NOT NULL REFERENCES users,
      category text NOT NULL CHECK (category IN ({CATEGORIES})),
      drop_id uuid REFERENCES drops,
      bid_ids uuid[] NOT NULL DEFAULT '{{}}'
        CHECK (array_ndims(bid_ids) IS NULL OR array_ndims(bid_ids) = 1)
        CHECK (cardinality(bid_ids) <= 10)
        CHECK (array_position(bid_ids, NULL) IS NULL),
      message text NOT NULL CHECK (length(message) BETWEEN 1 AND 2000 AND message ~ '\S'),
      status text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN')),
      created_at timestamptz NOT NULL DEFAULT date_trunc('milliseconds', clock_timestamp())
    )
    """,
    "CREATE INDEX support_cases_user_created_idx ON support_cases (user_id, created_at)",
    "CREATE INDEX support_cases_created_idx ON support_cases (created_at DESC, id DESC)",
    # ------------------------------------------------------------------ grants
    "REVOKE ALL ON daily_roots, daily_root_drops, support_cases FROM PUBLIC",
    "GRANT SELECT, INSERT ON daily_roots, daily_root_drops, support_cases TO drop_app",
    "GRANT SELECT ON daily_roots, daily_root_drops TO drop_readonly",
    f"GRANT SELECT ({CASE_READ_COLUMNS}) ON support_cases TO drop_readonly",
)

DOWNGRADE: tuple[str, ...] = (
    "DROP TABLE IF EXISTS support_cases",
    "DROP TABLE IF EXISTS daily_root_drops",
    "DROP TABLE IF EXISTS daily_roots",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
