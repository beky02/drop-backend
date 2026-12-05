"""B34a: polls, "You pick the next prize" (plan D5–D8): `polls`, `poll_options`, `poll_votes`.

Revision ID: 0026_polls
Revises: 0025_product_kinds
Create Date: 2026-12-05

0001–0025 are committed, so they are never edited (CLAUDE.md). Every database rule both halves of B34 need is
here: B34b (the vote) has no migration.

- **`polls`**: a title (1–120 characters, one line), `opens_at` < `ends_at` (at most 2,160 hours apart: 90
  days of 24 hours whatever the session's time zone, security review n1), a status (DRAFT, OPEN, CLOSED =
  `core.polls.STATUSES`), `opened_at` / `closed_at` stamped by the database clock, the admin who made it
  (`created_by`: an admin id, as `admin_approvals` keeps it; admins aren't users) and `created_at`.
  - **`polls_one_open`**: a unique index on a constant over the OPEN rows, so at most one poll is OPEN; of two
    opens at once the second gets 23505 (the route answers 409).
  - **`guard_poll`** (BEFORE INSERT, UPDATE or DELETE): a poll is born a DRAFT and never removed; its title,
    times, author and birth never change; its status moves DRAFT → OPEN (only while `clock_timestamp() <
    ends_at`), DRAFT → CLOSED or OPEN → CLOSED, and nothing else (an update that doesn't move it is refused
    too). It stamps the times itself, each from one clock read after the row's lock (the UPDATE locks the
    row before a BEFORE ROW trigger runs): `opened_at` = the database clock on opening, `closed_at` = the
    earlier of the database clock and `ends_at` on closing (an open poll past its end closes at its end), and
    `created_at` on insert. So `drop_app` updates `status` only (its one column grant). No truncate either.
- **`poll_options`**: a label (1–120 characters, one line) at a position 1–6, unique per poll; `(poll_id, id)`
  is unique, the target of the votes' composite key. **Insert-only** (`forbid_mutation`, as 0001's append-only
  tables, and no truncate), and **`guard_poll_option`** (BEFORE INSERT) takes options only into a DRAFT poll
  (its row `FOR SHARE`), so options never change once a poll is OPEN.
- **`poll_votes`**: (poll, option, user, `created_at`). **PRIMARY KEY (poll_id, user_id)**: one vote per
  player, never changed (two first votes at once: the second is 23505), and the one indexed lookup `GET /me`
  needs (B34b). **FOREIGN KEY (poll_id, option_id) → poll_options (poll_id, id)**: an option of another poll
  is 23503. The index on (poll_id, option_id) makes the count of each option an index-only scan (plan D3).
  **Insert-only** (`forbid_mutation` for UPDATE and DELETE, no truncate: rule 4's pattern).
  **`guard_poll_vote`** (BEFORE INSERT) is the vote's backstop: it takes the OPEN poll's row `FOR SHARE` (an
  admin's close waits for the vote, or the vote sees the close), then reads the clock (after the lock: rule 2,
  concurrency review MINOR 1), and refuses (55000, `object_not_in_prerequisite_state`) unless
  `opens_at <= clock_timestamp() < ends_at`; `created_at` is that clock, whatever the insert says. Row share
  locks let a stream of votes keep an admin's close or open waiting (its 2 s `lock_timeout`, then 503: retry):
  fine at the vote rates expected; past ~500 votes a second, fair advisory locks would need a new migration
  (concurrency review MINOR 2, a BACKLOG row).
- **Grants:** `drop_app` SELECT, INSERT on the three tables and UPDATE (status) on `polls`, nothing else (no
  DELETE, no TRUNCATE). `drop_readonly` reads `polls` and `poll_options`, and **nothing of `poll_votes`**
  (security review M1: a vote's time to the millisecond, matched with the `idempotency_keys` row B34b's vote
  stores in the same transaction, would name the voter; rule 11). Totals come from the API.
- **Locks: apply it between drops** (as 0021–0025; concurrency review NIT 4). Three new tables;
  `REFERENCES users` takes a brief SHARE ROW EXCLUSIVE on `users` (an empty table: no scan), bounded by a 2 s
  `lock_timeout` (55P03: retry). While it waits, writes to `users` queue behind it, the join's first-time
  entry-fee tick among them, which runs with a LIVE drop's row held: bids could wait that long. No table the
  bid transaction writes is altered. `users` is in `tools/selection.py` `BID_TABLES`, so the gate runs every
  perf test for this revision (owed, BACKLOG §3). Deploy: migrate first, then the code (on 0025 the routes
  fail with 42P01).
- **Downgrade** refuses (23001 `restrict_violation`) while any poll exists: its record and votes would be
  lost. Otherwise it drops the three tables and the three functions. The code before B34a runs on 0026
  unchanged (it never reads these tables): roll the code back first, then downgrade.

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from alembic import op

revision: str = "0026_polls"
down_revision: str | None = "0025_product_kinds"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES: Final = ("DRAFT", "OPEN", "CLOSED")  # = core.polls.STATUSES
TEXT_MAX: Final = 120  # a title's and a label's (the admin schema's `Name`)
MAX_OPTIONS: Final = 6  # = core.polls.MAX_OPTIONS
MAX_SPAN: Final = "2160 hours"  # opens_at → ends_at: 90 days of 24 h (plan D7; no time-zone day arithmetic)
INSERT_ONLY: Final = ("poll_options", "poll_votes")
FUNCTIONS: Final = ("guard_poll", "guard_poll_option", "guard_poll_vote")
# One line, no control character (C0, DEL, C1, U+2028/9): the regex engine reads the `\xHH` / `\uHHHH` escapes
_ONE_LINE: Final = r"!~ '[\x01-\x1f\x7f-\x9f  ]'"


def _text(column: str) -> str:
    return f"CHECK (char_length({column}) BETWEEN 1 AND {TEXT_MAX} AND {column} {_ONE_LINE})"


def _ms(column: str) -> str:
    return f"CHECK ({column} = date_trunc('milliseconds', {column}))"


UPGRADE: Final = (
    "SET LOCAL lock_timeout = '2s'",
    f"""
    CREATE TABLE polls (
      id uuid PRIMARY KEY,
      title text NOT NULL {_text("title")},
      status text NOT NULL DEFAULT 'DRAFT' CHECK (status IN ({",".join(f"'{s}'" for s in STATUSES)})),
      opens_at timestamptz NOT NULL {_ms("opens_at")},
      ends_at timestamptz NOT NULL {_ms("ends_at")},
      opened_at timestamptz {_ms("opened_at")},
      closed_at timestamptz {_ms("closed_at")},
      created_by uuid NOT NULL,
      created_at timestamptz NOT NULL DEFAULT date_trunc('milliseconds', clock_timestamp()),
      CHECK (opens_at < ends_at AND ends_at <= opens_at + interval '{MAX_SPAN}'),
      CHECK (status <> 'DRAFT' OR opened_at IS NULL),
      CHECK (status <> 'OPEN' OR opened_at IS NOT NULL),
      CHECK ((status = 'CLOSED') = (closed_at IS NOT NULL)),
      CHECK (closed_at <= ends_at)
    )
    """,
    "CREATE UNIQUE INDEX polls_one_open ON polls ((true)) WHERE status = 'OPEN'",
    "CREATE INDEX polls_created_idx ON polls (created_at DESC, id DESC)",
    """
    CREATE FUNCTION guard_poll() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    DECLARE
      v_now timestamptz;
    BEGIN
      IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'DRAFT' OR NEW.opened_at IS NOT NULL OR NEW.closed_at IS NOT NULL THEN
          RAISE EXCEPTION 'a poll is made a DRAFT' USING ERRCODE = 'check_violation';
        END IF;
        NEW.created_at := date_trunc('milliseconds', clock_timestamp());
        RETURN NEW;
      END IF;
      IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'polls are never removed' USING ERRCODE = 'insufficient_privilege';
      END IF;
      IF (NEW.id, NEW.title, NEW.opens_at, NEW.ends_at, NEW.created_by, NEW.created_at)
         IS DISTINCT FROM (OLD.id, OLD.title, OLD.opens_at, OLD.ends_at, OLD.created_by, OLD.created_at) THEN
        RAISE EXCEPTION 'a poll''s title and times never change' USING ERRCODE = 'check_violation';
      END IF;
      v_now := clock_timestamp();  -- one read, after the row's lock
      IF OLD.status = 'DRAFT' AND NEW.status = 'OPEN' THEN
        IF v_now >= OLD.ends_at THEN
          RAISE EXCEPTION 'a poll past its end is never opened' USING ERRCODE = 'check_violation';
        END IF;
        NEW.opened_at := date_trunc('milliseconds', v_now);
        NEW.closed_at := NULL;
      ELSIF OLD.status IN ('DRAFT', 'OPEN') AND NEW.status = 'CLOSED' THEN
        NEW.opened_at := OLD.opened_at;
        NEW.closed_at := date_trunc('milliseconds', least(v_now, OLD.ends_at));
      ELSE
        RAISE EXCEPTION 'a poll moves DRAFT -> OPEN -> CLOSED, or DRAFT -> CLOSED, only'
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER polls_guard BEFORE INSERT OR UPDATE OR DELETE ON polls "
    "FOR EACH ROW EXECUTE FUNCTION guard_poll()",
    "CREATE TRIGGER polls_no_truncate BEFORE TRUNCATE ON polls "
    "FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation()",
    f"""
    CREATE TABLE poll_options (
      id uuid PRIMARY KEY,
      poll_id uuid NOT NULL REFERENCES polls,
      label text NOT NULL {_text("label")},
      position smallint NOT NULL CHECK (position BETWEEN 1 AND {MAX_OPTIONS}),
      UNIQUE (poll_id, position),
      UNIQUE (poll_id, id)
    )
    """,
    """
    CREATE FUNCTION guard_poll_option() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      PERFORM 1 FROM public.polls WHERE id = NEW.poll_id AND status = 'DRAFT' FOR SHARE;
      IF NOT FOUND THEN
        RAISE EXCEPTION 'options are added to a DRAFT poll only' USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER poll_options_guard BEFORE INSERT ON poll_options "
    "FOR EACH ROW EXECUTE FUNCTION guard_poll_option()",
    """
    CREATE TABLE poll_votes (
      poll_id uuid NOT NULL,
      option_id uuid NOT NULL,
      user_id uuid NOT NULL REFERENCES users,
      created_at timestamptz NOT NULL DEFAULT date_trunc('milliseconds', clock_timestamp()),
      PRIMARY KEY (poll_id, user_id),
      FOREIGN KEY (poll_id, option_id) REFERENCES poll_options (poll_id, id)
    )
    """,
    "CREATE INDEX poll_votes_option_idx ON poll_votes (poll_id, option_id)",
    """
    CREATE FUNCTION guard_poll_vote() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    DECLARE
      v_opens timestamptz;
      v_ends timestamptz;
      v_now timestamptz;
    BEGIN
      SELECT opens_at, ends_at INTO v_opens, v_ends FROM public.polls
        WHERE id = NEW.poll_id AND status = 'OPEN' FOR SHARE;
      v_now := clock_timestamp();  -- after the lock (rule 2)
      IF v_ends IS NULL OR NOT (v_opens <= v_now AND v_now < v_ends) THEN
        RAISE EXCEPTION 'the poll is not open for votes' USING ERRCODE = 'object_not_in_prerequisite_state';
      END IF;
      NEW.created_at := date_trunc('milliseconds', v_now);
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER poll_votes_guard BEFORE INSERT ON poll_votes "
    "FOR EACH ROW EXECUTE FUNCTION guard_poll_vote()",
    *(
        f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
        "FOR EACH ROW EXECUTE FUNCTION forbid_mutation()"
        for t in INSERT_ONLY
    ),
    *(
        f"CREATE TRIGGER {t}_no_truncate BEFORE TRUNCATE ON {t} "
        "FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation()"
        for t in INSERT_ONLY
    ),
    *(f"REVOKE EXECUTE ON FUNCTION {name}() FROM PUBLIC" for name in FUNCTIONS),
    "COMMENT ON TABLE poll_votes IS 'B34: one vote per player per poll, never changed; who voted is private'",
    # ------------------------------------------------------------------ grants
    "REVOKE ALL ON polls, poll_options, poll_votes FROM PUBLIC",
    "GRANT SELECT, INSERT ON polls, poll_options, poll_votes TO drop_app",
    "GRANT UPDATE (status) ON polls TO drop_app",
    "GRANT SELECT ON polls, poll_options TO drop_readonly",  # never poll_votes (security review M1)
)

_NO_POLLS: Final = """
    DO $$
    BEGIN
      IF EXISTS (SELECT 1 FROM public.polls) THEN
        RAISE EXCEPTION 'polls exist: undoing 0026 would lose them and their votes'
          USING ERRCODE = 'restrict_violation';
      END IF;
    END $$
"""

DOWNGRADE: Final = (
    "SET LOCAL lock_timeout = '2s'",
    _NO_POLLS,
    "DROP TABLE poll_votes, poll_options, polls",  # their triggers and the index go with them
    *(f"DROP FUNCTION {name}()" for name in FUNCTIONS),
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in DOWNGRADE:
        op.execute(stmt)
