"""B34b: `drop_readonly` reads nothing of `idempotency_keys` (B34b security review m1; plan D12).

Revision ID: 0027_keys_unread
Revises: 0026_polls
Create Date: 2026-12-05

0007 let `drop_readonly` read `idempotency_keys (user_id, key, status_code, created_at)` for the payment
review (0011 took `request_hash` back). Nothing that runs as `drop_readonly` reads the table: no query in
`app/` or `tools/`, no runbook. Since B34b every vote stores its 201 there, microseconds after the vote:
the voter and the time to the microsecond, matched with the live totals of `GET /polls/current` (a token
or a query skips the shared copy), would name a voter's choice whenever no other vote lands in the same
gap (B34b security review m1, the kind of link B34a's M1 closed by keeping `poll_votes` from
`drop_readonly`). So the four columns are revoked: `drop_readonly` reads nothing of `idempotency_keys`, as
of `idempotency_claims` (0010) and `poll_votes` (0026). `drop_app` and the migrator keep their grants; the
stored answers and the hash were already unreadable to `drop_readonly`.

- **Locks:** a grant change only (the catalogue's `relacl` and the column ACLs): no lock on the table, no
  scan or rewrite (checked on Postgres 16: a column REVOKE holds nothing on the relation). Safe while
  drops run; the bid transaction (the join stores its key here) is untouched. `idempotency_keys` is in
  `tools/selection.py` `BID_TABLES`, so the gate runs every perf test for this revision (owed, BACKLOG
  §3).
- **Deploy:** any order with the code (no code reads these columns as `drop_readonly`); after 0026.
- **Downgrade** gives 0007's four columns back.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from alembic import op

revision: str = "0027_keys_unread"
down_revision: str | None = "0026_polls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 0007's grant, less 0011's `request_hash`; literal statements (no SQL built from strings: S608)
UPGRADE: Final = (
    "SET LOCAL lock_timeout = '2s'",
    "REVOKE SELECT (user_id, key, status_code, created_at) ON idempotency_keys FROM drop_readonly",
)

DOWNGRADE: Final = (
    "SET LOCAL lock_timeout = '2s'",
    "GRANT SELECT (user_id, key, status_code, created_at) ON idempotency_keys TO drop_readonly",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
