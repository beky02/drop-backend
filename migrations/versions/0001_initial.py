"""Initial schema: TDD §4 + §4.1 (v1.1), ADR-008, and the B03 plan additions.

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-20

Runs as `drop_migrator` (the owner of everything). The roles `drop_app` and `drop_readonly` must already
exist (dev: infra/postgres/init/01-roles.sql; prod: ops). This migration only GRANTs to them, so a missing
role fails the upgrade loudly.

Statements are executed one by one: asyncpg prepares each statement, so it can't run several at once.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APPEND_ONLY = ("ledger_entries", "bids", "bid_attempts", "payment_events", "audit_log", "idempotency_keys")

# app: SELECT, INSERT, UPDATE (projections and mutable state)
APP_RW = (
    "users",
    "user_limits",
    "spend_counters",
    "products",
    "drops",
    "registrations",
    "wallets",
    "free_tokens",
    "topup_orders",
    "awards",
    "prize_claims",
    "outbox",
)
APP_DELETE = ("registrations", "prize_claims")  # leave before start; 90-day contact-phone purge
APP_INSERT_ONLY = ("claim_contact_attempts",)
APP_READ_ONLY = ("feature_flags", "deployment")

ALL_TABLES = (
    "users",
    "user_limits",
    "spend_counters",
    "products",
    "drops",
    "wallets",
    "ledger_entries",
    "registrations",
    "free_tokens",
    "bids",
    "bid_attempts",
    "idempotency_keys",
    "topup_orders",
    "payment_events",
    "awards",
    "prize_claims",
    "claim_contact_attempts",
    "audit_log",
    "outbox",
    "feature_flags",
    "deployment",
)

DEBIT_TYPES = "'BID_DEBIT','ENTRY_FEE_DEBIT','RETURN_TO_TELEBIRR_DEBIT'"
CREDIT_TYPES = (
    "'TOPUP_CREDIT','ENTRY_FEE_REFUND','DROP_CANCEL_REFUND','DISPUTE_REFUND','RETURN_REVERSAL','TEST_CREDIT'"
)
REVERSAL_TYPES = "'ENTRY_FEE_REFUND','DROP_CANCEL_REFUND','DISPUTE_REFUND','RETURN_REVERSAL'"


def _ms(col: str) -> str:
    """CHECK that a clock column is millisecond-aligned (core hashes and compares in ms)."""
    return f"CHECK ({col} = date_trunc('milliseconds', {col}))"


TABLES: tuple[str, ...] = (
    # TDD §3.4 guardrail backstop: entry fee + ladder total <= ETB 200 (core.fees validates first)
    """
    CREATE FUNCTION ladder_total(fees bigint[]) RETURNS bigint
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SET search_path = pg_catalog, pg_temp
    AS $$ SELECT coalesce(sum(f), 0)::bigint FROM unnest(fees) AS f $$
    """,
    # ------------------------------------------------------------------ users & identity
    """
    CREATE TABLE users (
      id uuid PRIMARY KEY,
      telebirr_open_id text UNIQUE NOT NULL,
      msisdn text NOT NULL,
      display_name text NOT NULL,
      handle text UNIQUE NOT NULL,
      kyc_level smallint NOT NULL,
      dob date,
      status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','SUSPENDED','CLOSED')),
      consent_version text,
      consent_at timestamptz,
      locale text NOT NULL DEFAULT 'am' CHECK (locale IN ('am','en','om')),
      show_masked_phone boolean NOT NULL DEFAULT false,
      reminders_enabled boolean NOT NULL DEFAULT true,
      sms_reminders boolean NOT NULL DEFAULT false,
      new_drop_alerts boolean NOT NULL DEFAULT false,
      created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE user_limits (
      user_id uuid PRIMARY KEY REFERENCES users,
      daily_limit_santim bigint NOT NULL DEFAULT 30000 CHECK (daily_limit_santim >= 0),
      monthly_limit_santim bigint NOT NULL DEFAULT 200000 CHECK (monthly_limit_santim >= 0),
      pending_daily_limit_santim bigint CHECK (pending_daily_limit_santim >= 0),
      pending_monthly_limit_santim bigint CHECK (pending_monthly_limit_santim >= 0),
      pending_effective_at timestamptz,
      break_until timestamptz,
      excluded_until timestamptz
    )
    """,
    r"""
    CREATE TABLE spend_counters (
      user_id uuid NOT NULL REFERENCES users,
      period text NOT NULL CHECK (period ~ '^(D:\d{4}-\d{2}-\d{2}|M:\d{4}-\d{2})$'),
      spent_santim bigint NOT NULL DEFAULT 0 CHECK (spent_santim >= 0),
      PRIMARY KEY (user_id, period)
    )
    """,
    # ------------------------------------------------------------------ products & drops
    """
    CREATE TABLE products (
      id uuid PRIMARY KEY,
      name text NOT NULL,
      specs jsonb NOT NULL,
      condition text NOT NULL,
      cost_santim bigint NOT NULL CHECK (cost_santim >= 0),
      reference_price_santim bigint CHECK (reference_price_santim >= 0),
      reference_evidence jsonb NOT NULL,
      retailer_reference text,
      stock int NOT NULL CHECK (stock >= 0),
      created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    f"""
    CREATE TABLE drops (
      id uuid PRIMARY KEY,
      product_id uuid NOT NULL REFERENCES products,
      status text NOT NULL CHECK (status IN ('DRAFT','SCHEDULED','POSTPONED','LIVE','PAUSED',
              'CLOSED','AWARDED','NO_WINNER','FULFILLED','FORFEITED','CANCELLED')),
      registration_opens_at timestamptz NOT NULL,
      start_at timestamptz NOT NULL,
      fee_ladder_santim bigint[] NOT NULL,
      phases jsonb NOT NULL,
      max_duration_s int NOT NULL DEFAULT 10800 CHECK (max_duration_s > 0),
      min_registrations int NOT NULL CHECK (min_registrations >= 0),
      entry_fee_santim bigint NOT NULL DEFAULT 0 CHECK (entry_fee_santim BETWEEN 0 AND 5000),
      started_at timestamptz {_ms("started_at")},
      deadline_at timestamptz {_ms("deadline_at")},
      paused_at timestamptz {_ms("paused_at")},
      paused_total_ms bigint NOT NULL DEFAULT 0 CHECK (paused_total_ms >= 0),
      last_seq bigint NOT NULL DEFAULT 0 CHECK (last_seq >= 0),
      leader_user_id uuid REFERENCES users,
      genesis_hash bytea CHECK (octet_length(genesis_hash) = 32),
      last_bid_hash bytea CHECK (octet_length(last_bid_hash) = 32),
      closed_at timestamptz {_ms("closed_at")},
      version int NOT NULL DEFAULT 0,
      CHECK (array_ndims(fee_ladder_santim) = 1),
      CHECK (array_length(fee_ladder_santim, 1) BETWEEN 1 AND 10),
      CHECK (array_position(fee_ladder_santim, NULL) IS NULL),
      CHECK (0 < ALL (fee_ladder_santim)),
      CHECK (entry_fee_santim + public.ladder_total(fee_ladder_santim) <= 20000),
      CHECK (jsonb_typeof(phases) = 'array'),
      -- core.clock.hard_stop: the safety stop always wins (deadline never past it)
      CHECK (deadline_at IS NULL OR started_at IS NULL OR deadline_at <= started_at
             + make_interval(secs => max_duration_s) + paused_total_ms * interval '1 millisecond')
    )
    """,
    "CREATE INDEX drops_status_start_at_idx ON drops (status, start_at)",
    "CREATE INDEX drops_live_deadline_idx ON drops (status, deadline_at) WHERE status = 'LIVE'",
    # ------------------------------------------------------------------ wallet (before bids: FK order)
    """
    CREATE TABLE wallets (
      user_id uuid PRIMARY KEY REFERENCES users,
      -- ETB 1,000 cap is enforced in modules/wallet for new money; refunds may exceed it (plan K1).
      -- ETB 2,000 is the hard backstop.
      balance_santim bigint NOT NULL DEFAULT 0 CHECK (balance_santim >= 0 AND balance_santim <= 200000),
      version int NOT NULL DEFAULT 0
    )
    """,
    f"""
    CREATE TABLE ledger_entries (
      id uuid PRIMARY KEY,
      user_id uuid NOT NULL REFERENCES users,
      type text NOT NULL CHECK (type IN ({DEBIT_TYPES},{CREDIT_TYPES},'ADMIN_ADJUSTMENT')),
      amount_santim bigint NOT NULL,
      balance_before_santim bigint NOT NULL CHECK (balance_before_santim >= 0),
      balance_after_santim bigint NOT NULL CHECK (balance_after_santim BETWEEN 0 AND 200000),
      ref_type text NOT NULL,
      ref_id uuid NOT NULL,
      -- the debit a refund/reversal gives back; UNIQUE = each debit is reversed at most once
      reverses_entry_id uuid UNIQUE REFERENCES ledger_entries,
      idempotency_key text NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 200),
      -- wallets.version after this entry: orders a user's ledger without trusting the wall clock
      wallet_version int NOT NULL CHECK (wallet_version >= 1),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      UNIQUE (user_id, idempotency_key),
      UNIQUE (user_id, wallet_version),
      CHECK (balance_after_santim = balance_before_santim + amount_santim),
      CHECK (CASE WHEN type IN ({DEBIT_TYPES}) THEN amount_santim < 0
                  WHEN type = 'ADMIN_ADJUSTMENT' THEN amount_santim <> 0
                  ELSE amount_santim > 0 END),
      CHECK ((reverses_entry_id IS NOT NULL) = (type IN ({REVERSAL_TYPES}))),
      CHECK (ref_type = CASE type
               WHEN 'BID_DEBIT' THEN 'BID' WHEN 'DROP_CANCEL_REFUND' THEN 'BID'
               WHEN 'ENTRY_FEE_DEBIT' THEN 'REGISTRATION' WHEN 'ENTRY_FEE_REFUND' THEN 'REGISTRATION'
               WHEN 'TOPUP_CREDIT' THEN 'TOPUP_ORDER'
               WHEN 'RETURN_TO_TELEBIRR_DEBIT' THEN 'RETURN' WHEN 'RETURN_REVERSAL' THEN 'RETURN'
               WHEN 'DISPUTE_REFUND' THEN 'DISPUTE'
               WHEN 'ADMIN_ADJUSTMENT' THEN 'ADMIN'
               WHEN 'TEST_CREDIT' THEN 'TEST' END)
    )
    """,
    "CREATE INDEX ledger_entries_user_created_idx ON ledger_entries (user_id, created_at DESC)",
    """
    CREATE TABLE registrations (
      drop_id uuid NOT NULL REFERENCES drops,
      user_id uuid NOT NULL REFERENCES users,
      registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      bids_used smallint NOT NULL DEFAULT 0 CHECK (bids_used BETWEEN 0 AND 10),
      spent_santim bigint NOT NULL DEFAULT 0 CHECK (spent_santim >= 0),
      entry_fee_santim bigint NOT NULL DEFAULT 0 CHECK (entry_fee_santim BETWEEN 0 AND 5000),
      entry_ledger_entry_id uuid UNIQUE REFERENCES ledger_entries,
      status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','REFUNDED')),
      PRIMARY KEY (drop_id, user_id),
      CONSTRAINT entry_paid CHECK ((entry_fee_santim = 0) = (entry_ledger_entry_id IS NULL))
    )
    """,
    """
    CREATE TABLE free_tokens (
      id uuid PRIMARY KEY,
      user_id uuid NOT NULL REFERENCES users,
      granted_at timestamptz NOT NULL,
      expires_at timestamptz NOT NULL,
      used_bid_id uuid,
      used_at timestamptz,
      voided_reason text,
      CHECK (expires_at > granted_at),
      CHECK ((used_bid_id IS NULL) = (used_at IS NULL))
    )
    """,
    "CREATE INDEX free_tokens_user_unused_idx ON free_tokens (user_id) "
    "WHERE used_at IS NULL AND voided_reason IS NULL",
    # ------------------------------------------------------------------ bids & attempts
    f"""
    CREATE TABLE bids (
      id uuid PRIMARY KEY,
      drop_id uuid NOT NULL REFERENCES drops,
      seq bigint NOT NULL CHECK (seq >= 1),
      user_id uuid NOT NULL REFERENCES users,
      handle text NOT NULL,                       -- snapshot of the handle that was hashed (B02 C9)
      bid_number smallint NOT NULL CHECK (bid_number BETWEEN 1 AND 10),
      fee_santim bigint NOT NULL CHECK (fee_santim > 0),
      paid_with text NOT NULL CHECK (paid_with IN ('BALANCE','FREE_TOKEN')),
      ledger_entry_id uuid UNIQUE REFERENCES ledger_entries,
      free_token_id uuid UNIQUE REFERENCES free_tokens,
      accepted_at timestamptz NOT NULL {_ms("accepted_at")},
      deadline_after timestamptz NOT NULL {_ms("deadline_after")},
      prev_hash bytea NOT NULL CHECK (octet_length(prev_hash) = 32),
      hash bytea NOT NULL CHECK (octet_length(hash) = 32),
      UNIQUE (drop_id, seq),
      UNIQUE (drop_id, user_id, bid_number),
      CHECK ((paid_with = 'BALANCE') = (ledger_entry_id IS NOT NULL)),
      CHECK ((paid_with = 'FREE_TOKEN') = (free_token_id IS NOT NULL))
    )
    """,
    "CREATE INDEX bids_drop_user_idx ON bids (drop_id, user_id)",
    """
    CREATE TABLE bid_attempts (
      id uuid PRIMARY KEY,
      drop_id uuid,                               -- no FK: attempts on unknown drops are recorded too
      user_id uuid NOT NULL REFERENCES users,
      idempotency_key text NOT NULL,
      expected_bid_number smallint,
      outcome text NOT NULL CHECK (outcome IN ('ACCEPTED','REJECTED')),
      reason text,
      bid_id uuid REFERENCES bids,
      received_at timestamptz NOT NULL,
      decided_at timestamptz NOT NULL,
      client_meta jsonb,
      UNIQUE (user_id, idempotency_key),
      CHECK ((outcome = 'ACCEPTED') = (bid_id IS NOT NULL))
    )
    """,
    """
    CREATE TABLE idempotency_keys (
      user_id uuid NOT NULL REFERENCES users,
      key text NOT NULL CHECK (length(key) BETWEEN 1 AND 200),
      request_hash bytea NOT NULL,
      response_json jsonb NOT NULL,
      status_code smallint NOT NULL CHECK (status_code BETWEEN 200 AND 599),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (user_id, key)
    )
    """,
    # ------------------------------------------------------------------ telebirr
    """
    CREATE TABLE topup_orders (
      id uuid PRIMARY KEY,
      user_id uuid NOT NULL REFERENCES users,
      amount_santim bigint NOT NULL CHECK (amount_santim > 0),
      status text NOT NULL CHECK (status IN ('PENDING','PAID','FAILED','EXPIRED')),
      telebirr_trade_no text UNIQUE,
      refunded_santim bigint NOT NULL DEFAULT 0 CHECK (refunded_santim BETWEEN 0 AND amount_santim),
      created_at timestamptz NOT NULL DEFAULT now(),
      paid_at timestamptz
    )
    """,
    "CREATE INDEX topup_orders_user_created_idx ON topup_orders (user_id, created_at)",
    """
    CREATE TABLE payment_events (
      id uuid PRIMARY KEY,
      source text NOT NULL,
      raw_body jsonb NOT NULL,
      signature_valid boolean NOT NULL,
      merch_order_id uuid,
      received_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX payment_events_merch_order_idx ON payment_events (merch_order_id)",
    # ------------------------------------------------------------------ awards & claims
    """
    CREATE TABLE awards (
      drop_id uuid PRIMARY KEY REFERENCES drops,
      winner_user_id uuid NOT NULL REFERENCES users,
      winning_bid_id uuid NOT NULL UNIQUE REFERENCES bids,
      closed_at timestamptz NOT NULL,
      claim_deadline timestamptz NOT NULL,
      fulfilment_status text NOT NULL DEFAULT 'UNCLAIMED',
      delivery jsonb,
      proof jsonb
    )
    """,
    """
    CREATE TABLE prize_claims (
      drop_id uuid PRIMARY KEY REFERENCES awards(drop_id),
      recipient_name text NOT NULL,
      contact_phone text NOT NULL,
      status text NOT NULL CHECK (status IN ('DETAILS_CONFIRMED','CALLING','UNREACHABLE',
            'CALLBACK_REQUESTED','DELIVERY_AGREED','OUT_FOR_DELIVERY','DELIVERED','FORFEITED')),
      agreed_slot jsonb,
      delivered_at timestamptz,
      proof jsonb,
      updated_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE claim_contact_attempts (
      id uuid PRIMARY KEY,
      drop_id uuid NOT NULL REFERENCES prize_claims,
      agent_id uuid NOT NULL,
      attempted_at timestamptz NOT NULL DEFAULT now(),
      outcome text NOT NULL CHECK (outcome IN ('REACHED','NO_ANSWER','BUSY','WRONG_NUMBER')),
      note text
    )
    """,
    # ------------------------------------------------------------------ audit, outbox, flags
    f"""
    CREATE TABLE audit_log (
      id bigserial PRIMARY KEY,
      actor_type text NOT NULL,
      actor_id uuid,
      action text NOT NULL,
      entity text NOT NULL,
      entity_id uuid,
      data jsonb NOT NULL DEFAULT '{{}}'::jsonb,
      ip inet,
      at timestamptz NOT NULL DEFAULT date_trunc('milliseconds', clock_timestamp()) {_ms("at")},
      prev_hash bytea CHECK (octet_length(prev_hash) = 32),
      hash bytea NOT NULL CHECK (octet_length(hash) = 32)
    )
    """,
    "CREATE INDEX audit_log_entity_idx ON audit_log (entity, entity_id)",
    """
    CREATE TABLE outbox (
      id bigserial PRIMARY KEY,
      topic text NOT NULL,
      payload jsonb NOT NULL,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      published_at timestamptz
    )
    """,
    "CREATE INDEX outbox_unpublished_idx ON outbox (id) WHERE published_at IS NULL",
    """
    CREATE TABLE feature_flags (
      key text PRIMARY KEY,
      enabled boolean NOT NULL DEFAULT false,
      clearance_ref text,
      approved_by uuid[],
      changed_at timestamptz
    )
    """,
    # One row, written only by the migrator. Read by the TEST_CREDIT guard (plan K6): a custom GUC such as
    # `drop.env` can be SET by any session, so it can't be trusted to stop the app role.
    """
    CREATE TABLE deployment (
      singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
      env text NOT NULL CHECK (env IN ('dev','test','staging','production'))
    )
    """,
)

FUNCTIONS: tuple[str, ...] = (
    """
    CREATE FUNCTION forbid_mutation() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      RAISE EXCEPTION 'table % is append-only (% refused)', TG_TABLE_NAME, TG_OP
        USING ERRCODE = 'insufficient_privilege';
    END $$
    """,
    # Fail closed: TEST_CREDIT is allowed only when the deployment row says dev/test/staging.
    """
    CREATE FUNCTION reject_test_credit_outside_test() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    DECLARE
      v_env text;
    BEGIN
      SELECT d.env INTO v_env FROM public.deployment d WHERE d.singleton;
      IF v_env IS NULL OR v_env NOT IN ('dev','test','staging') THEN
        RAISE EXCEPTION 'TEST_CREDIT is not allowed in env %', coalesce(v_env, '<unset>')
          USING ERRCODE = 'check_violation';
      END IF;
      RETURN NEW;
    END $$
    """,
    # TDD §5.5: leaving is allowed only when no entry fee was paid (and, by extension, no bid was made).
    """
    CREATE FUNCTION forbid_paid_registration_delete() RETURNS trigger
    LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
    BEGIN
      IF OLD.entry_ledger_entry_id IS NOT NULL OR OLD.bids_used > 0 THEN
        RAISE EXCEPTION 'registration with a paid entry fee or bids cannot be deleted'
          USING ERRCODE = 'restrict_violation';
      END IF;
      RETURN OLD;
    END $$
    """,
    "CREATE TRIGGER registrations_paid_delete_guard BEFORE DELETE ON registrations "
    "FOR EACH ROW EXECUTE FUNCTION forbid_paid_registration_delete()",
    "CREATE TRIGGER ledger_entries_test_credit_guard BEFORE INSERT ON ledger_entries "
    "FOR EACH ROW WHEN (NEW.type = 'TEST_CREDIT') EXECUTE FUNCTION reject_test_credit_outside_test()",
)


def _grants() -> list[str]:
    out = [f"REVOKE ALL ON {t} FROM PUBLIC" for t in ALL_TABLES]
    out += [f"GRANT SELECT ON {t} TO drop_readonly" for t in ALL_TABLES]
    out += [f"GRANT SELECT, INSERT ON {t} TO drop_app" for t in APPEND_ONLY + APP_INSERT_ONLY]
    out += [f"GRANT SELECT, INSERT, UPDATE ON {t} TO drop_app" for t in APP_RW]
    out += [f"GRANT DELETE ON {t} TO drop_app" for t in APP_DELETE]
    out += [f"GRANT SELECT ON {t} TO drop_app" for t in APP_READ_ONLY]
    out += [f"GRANT USAGE ON SEQUENCE {s} TO drop_app" for s in ("audit_log_id_seq", "outbox_id_seq")]
    out += [
        f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
        "FOR EACH ROW EXECUTE FUNCTION forbid_mutation()"
        for t in APPEND_ONLY
    ]
    # Row triggers don't fire on TRUNCATE: stop the owner wiping append-only tables too.
    out += [
        f"CREATE TRIGGER {t}_no_truncate BEFORE TRUNCATE ON {t} "
        "FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation()"
        for t in APPEND_ONLY
    ]
    out += [
        "REVOKE EXECUTE ON FUNCTION forbid_mutation() FROM PUBLIC",
        "REVOKE EXECUTE ON FUNCTION reject_test_credit_outside_test() FROM PUBLIC",
        "REVOKE EXECUTE ON FUNCTION forbid_paid_registration_delete() FROM PUBLIC",
        # No role but the owner may create objects in public (CVE-2018-1058 pattern) or temp tables that
        # shadow real ones on a pooled connection. PG16 defaults already drop CREATE; be explicit anyway.
        "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        "DO $$ BEGIN EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database()); END $$",
    ]
    return out


ENVS = ("dev", "test", "staging", "production")


def _deployment_env() -> str:
    """The env recorded for the TEST_CREDIT guard. Read from the process env only, never from `.env` or a
    default: a migration run that forgot DROP_ENV must not record 'dev' on a production database."""
    if context.is_offline_mode():
        raise RuntimeError("0001_initial must run online: the deployment env can't be decided in --sql mode")
    env = os.environ.get("DROP_ENV")
    if env not in ENVS:
        raise RuntimeError(f"set DROP_ENV to one of {ENVS} to migrate (got {env!r})")
    return env


def upgrade() -> None:
    env = _deployment_env()
    for stmt in (*TABLES, *FUNCTIONS, *_grants()):
        op.execute(stmt)
    op.execute(sa.text("INSERT INTO deployment (env) VALUES (:env)").bindparams(env=env))
    op.execute(
        "INSERT INTO feature_flags (key, enabled) VALUES "
        "('TOPUP_ENABLED', false), ('PAID_BIDDING_ENABLED', false), "
        "('FREE_TOKENS_ENABLED', false), ('PRIZE_FULFILLMENT_ENABLED', false)"
    )


def downgrade() -> None:
    # Restore the database default this migration revoked (CREATE on public stays revoked: PG16 default).
    op.execute("DO $$ BEGIN EXECUTE format('GRANT TEMPORARY ON DATABASE %I TO PUBLIC', current_database()); END $$")
    for t in reversed(ALL_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
    op.execute("DROP FUNCTION IF EXISTS reject_test_credit_outside_test()")
    op.execute("DROP FUNCTION IF EXISTS forbid_mutation()")
    op.execute("DROP FUNCTION IF EXISTS forbid_paid_registration_delete()")
    op.execute("DROP FUNCTION IF EXISTS ladder_total(bigint[])")
