"""B16: the phone login (ADR-018; plan §3.1).

Revision ID: 0014_phone_login
Revises: 0013_paid_bids_only
Create Date: 2026-11-26

0001–0013 are committed, so they are never edited (CLAUDE.md).

- **`users`:** the account is the phone number (ADR-018 Decision 1): `msisdn` UNIQUE; `telebirr_open_id` and
  `display_name` nullable (an account made by phone has neither; the prize claim asks for a name, B23);
  `locale` defaults to `en` (O8); handles are unique **ignoring case** (`lower(handle)`; the old
  case-sensitive UNIQUE stays, it costs nothing); `handle_changed_at` for B16c's once-per-30-days rename.
  Either unique index fails the migration if a database holds duplicates: none can in production, and the
  telebirr mock gives one open id per number.
- **`auth_sessions.revoke_reason`** gains `REPLAYED`: a replayed verify (or B16c's sign-up) mints a new
  session and revokes the first one's family (ADR-018 Decision 5).
- **`otp_numbers`:** one row per normalised number that asked for a code, keyed by an HMAC of the number
  (`AUTH_HASH_SECRET`: no plain number for someone who never signed up): the live code's HMAC, its expiry and
  use, the resend wait, the wrong tries in a row and the lock (O10), and verify's replay state (ADR-018
  Decision 5: kept with the code, hashed with the server secret, cleared when it expires).
- **`otp_sends`:** one row per code SMS sent (the number's and the client network's HMACs), kept 24 h, for the
  rolling caps (plan §3.3).
- **`signup_tokens`:** a new number's sign-up token (its HMAC only), bound to the number, 15 minutes, single
  use; the plain `msisdn` is kept because sign-up creates the account with it; a token voided (a replay
  issued a newer one) or used drops it at once, and the row is deleted at expiry (security review MINOR 4).
  B16c's sign-up replay state lives here too.
- Grants: `drop_app` reads and writes the three (the sweep deletes); `drop_readonly` gets none of them (hashes
  of secrets and a number).
- `lock_timeout` 2 s: the `users` ALTERs take an ACCESS EXCLUSIVE lock that every join's and bid's foreign-key
  check waits on; behind a long transaction this fails (retry the deploy) rather than queue them all. Both
  tables are locked first, `auth_sessions` before `users`, the order every authenticated read takes them in
  (`current_user`, the refresh, the gateway's session check), so the deploy can't deadlock with one
  (concurrency review M1). The wider `revoke_reason` CHECK is added `NOT VALID`: a superset can't fail an old
  row, so it needs no scan under the lock.
- Downgrade: a `REPLAYED` session becomes `LOGOUT` (it was ended for its holder); restoring NOT NULL fails
  while accounts made by phone exist (a downgrade can't hold them).

Runs as `drop_migrator`; statements one by one (asyncpg prepares each).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0014_phone_login"
down_revision: str | None = "0013_paid_bids_only"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REASONS_0002 = "'REUSE_DETECTED','LOGOUT','ADMIN','USER_SUSPENDED'"
REASONS = REASONS_0002 + ",'REPLAYED'"


def _hash(col: str) -> str:
    return f"CHECK ({col} IS NULL OR octet_length({col}) = 32)"


def _replay_all_or_none() -> str:
    return (
        "CHECK ((replay_key_hash IS NULL) = (replay_body_hash IS NULL) "
        "AND (replay_key_hash IS NULL) = (replay_until IS NULL))"
    )


UPGRADE: tuple[str, ...] = (
    "SET LOCAL lock_timeout = '2s'",
    "LOCK TABLE auth_sessions, users IN ACCESS EXCLUSIVE MODE",  # the authenticated reads' order
    # ------------------------------------------------------------------ users
    "ALTER TABLE users ALTER COLUMN telebirr_open_id DROP NOT NULL",
    "ALTER TABLE users ALTER COLUMN display_name DROP NOT NULL",
    "ALTER TABLE users ALTER COLUMN locale SET DEFAULT 'en'",
    "ALTER TABLE users ADD COLUMN handle_changed_at timestamptz",
    "CREATE UNIQUE INDEX users_msisdn_uq ON users (msisdn)",
    "CREATE UNIQUE INDEX users_handle_lower_uq ON users (lower(handle))",
    # ------------------------------------------------------------------ sessions
    "ALTER TABLE auth_sessions DROP CONSTRAINT auth_sessions_revoke_reason_check",
    f"ALTER TABLE auth_sessions ADD CONSTRAINT auth_sessions_revoke_reason_check "
    f"CHECK (revoke_reason IN ({REASONS})) NOT VALID",
    # ------------------------------------------------------------------ sign-up tokens
    f"""
    CREATE TABLE signup_tokens (
      id uuid PRIMARY KEY,
      token_hash bytea NOT NULL UNIQUE {_hash("token_hash")},  -- HMAC of the token, never the token
      phone_hash bytea NOT NULL {_hash("phone_hash")},
      msisdn text CHECK (msisdn ~ '^\\+251[79][0-9]{{8}}$'),  -- the account's number; NULL once voided or
      used created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      expires_at timestamptz NOT NULL,
      used_at timestamptz,
      voided_at timestamptz,                    -- a replayed verify issued a newer one
      user_id uuid REFERENCES users,            -- the account it made (B16c)
      replay_key_hash bytea {_hash("replay_key_hash")},
      replay_body_hash bytea {_hash("replay_body_hash")},
      replay_until timestamptz,
      replay_session_id uuid REFERENCES auth_sessions,
      CHECK (expires_at > created_at),
      CHECK (used_at IS NULL OR voided_at IS NULL),
      {_replay_all_or_none()}
    )
    """,
    "CREATE INDEX signup_tokens_phone_idx ON signup_tokens (phone_hash)",
    "CREATE INDEX signup_tokens_expires_idx ON signup_tokens (expires_at)",
    # ------------------------------------------------------------------ codes
    f"""
    CREATE TABLE otp_numbers (
      phone_hash bytea PRIMARY KEY {_hash("phone_hash")},  -- HMAC of the E.164 number
      code_hash bytea {_hash("code_hash")},              -- HMAC of the live code (bound to the number)
      code_expires_at timestamptz,
      code_used_at timestamptz,
      resend_at timestamptz,
      wrong_tries smallint NOT NULL DEFAULT 0 CHECK (wrong_tries >= 0),
      locked_until timestamptz,
      replay_key_hash bytea {_hash("replay_key_hash")},
      replay_body_hash bytea {_hash("replay_body_hash")},
      replay_until timestamptz,
      replay_session_id uuid REFERENCES auth_sessions,
      replay_signup_token_id uuid REFERENCES signup_tokens ON DELETE SET NULL,
      updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      CHECK ((code_hash IS NULL) = (code_expires_at IS NULL)),
      CHECK (code_used_at IS NULL OR code_hash IS NOT NULL),
      {_replay_all_or_none()}
    )
    """,
    f"""
    CREATE TABLE otp_sends (
      id uuid PRIMARY KEY,
      phone_hash bytea NOT NULL {_hash("phone_hash")},
      net_hash bytea NOT NULL {_hash("net_hash")},     -- HMAC of the client's IPv4 address or IPv6 /64
      sent_at timestamptz NOT NULL
    )
    """,
    # the sweep's token DELETE checks this foreign key (ON DELETE SET NULL) without a scan (concurrency N4)
    "CREATE INDEX otp_numbers_replay_token_idx ON otp_numbers (replay_signup_token_id) "
    "WHERE replay_signup_token_id IS NOT NULL",
    "CREATE INDEX otp_sends_phone_idx ON otp_sends (phone_hash, sent_at)",
    "CREATE INDEX otp_sends_sent_idx ON otp_sends (sent_at)",
    # ------------------------------------------------------------------ grants
    "REVOKE ALL ON otp_numbers, otp_sends, signup_tokens FROM PUBLIC",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON otp_numbers, signup_tokens TO drop_app",
    "GRANT SELECT, INSERT, DELETE ON otp_sends TO drop_app",
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '2s'")
    op.execute("DROP TABLE IF EXISTS otp_sends")
    op.execute("DROP TABLE IF EXISTS otp_numbers")
    op.execute("DROP TABLE IF EXISTS signup_tokens")
    op.execute("UPDATE auth_sessions SET revoke_reason = 'LOGOUT' WHERE revoke_reason = 'REPLAYED'")
    op.execute("ALTER TABLE auth_sessions DROP CONSTRAINT IF EXISTS auth_sessions_revoke_reason_check")
    op.execute(
        "ALTER TABLE auth_sessions ADD CONSTRAINT auth_sessions_revoke_reason_check "
        f"CHECK (revoke_reason IN ({REASONS_0002}))"
    )
    op.execute("DROP INDEX IF EXISTS users_handle_lower_uq")
    op.execute("DROP INDEX IF EXISTS users_msisdn_uq")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS handle_changed_at")
    op.execute("ALTER TABLE users ALTER COLUMN locale SET DEFAULT 'am'")
    op.execute("ALTER TABLE users ALTER COLUMN display_name SET NOT NULL")
    op.execute("ALTER TABLE users ALTER COLUMN telebirr_open_id SET NOT NULL")
