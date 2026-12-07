"""B03 criterion 1: `alembic upgrade head` on an empty DB, and `downgrade base` leaves nothing behind."""

from __future__ import annotations

import asyncio

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests._db import DbUrls, alembic_config

pytestmark = pytest.mark.slow

EXPECTED_COLUMNS: dict[str, set[str]] = {
    # TDD §4
    "users": {
        "id",
        "telebirr_open_id",
        "msisdn",
        "display_name",
        "handle",
        "kyc_level",
        "dob",
        "status",
        "consent_version",
        "consent_at",
        "created_at",
        # §4.1
        "locale",
        "show_masked_phone",
        "reminders_enabled",
        "sms_reminders",
        "new_drop_alerts",
        "handle_changed_at",  # B16 (0014)
        "entry_fee_ack_at",  # B20b (0018): the entry-fee tick
        "home_checklist_hidden",  # B22e (0021): Home's checklist closed
    },
    "user_limits": {
        "user_id",
        "daily_limit_santim",
        "monthly_limit_santim",
        "pending_daily_limit_santim",
        "pending_monthly_limit_santim",
        "pending_effective_at",
        "break_until",
        "excluded_until",
    },
    "spend_counters": {"user_id", "period", "spent_santim"},
    "products": {
        "id",
        "name",
        "specs",
        "condition",
        "cost_santim",
        "reference_price_santim",
        "reference_evidence",
        "stock",
        "created_at",
        "retailer_reference",
        # B05 (migration 0003)
        "images",
        "warranty",
        "delivery_terms",
        "reference_source",
        # B19a (migration 0015): the catalogue fields
        "category",
        "image_small",
        "image_medium",
        # B33 (migration 0025): business kits
        "kind",
        "items",
        # B36 (migration 0028): the prize content and the key order of `specs`
        "description",
        "key_facts",
        "highlights",
        "business_ideas",
        "images_small",
        "spec_order",
    },
    "drops": {
        "id",
        "product_id",
        "status",
        "registration_opens_at",
        "start_at",
        "fee_ladder_santim",
        "phases",
        "max_duration_s",
        "min_registrations",
        "started_at",
        "deadline_at",
        "paused_at",
        "paused_total_ms",  # ADR-008
        "last_seq",
        "leader_user_id",
        "last_bid_hash",
        "closed_at",
        "version",
        "entry_fee_santim",  # §4.1
        "genesis_hash",  # plan K8
        # B07 (migration 0005): engine state and the public cancel reason
        "funding_checked_at",
        "phase_soon_index",
        "cancel_reason",
        "code",  # B19a (migration 0015)
        "time_floor_at",  # B21f (migration 0020): the drop's time floor
        "postponed_from_start_at",  # B25 (0023): the first start of a drop an admin moved
    },
    "registrations": {
        "drop_id",
        "user_id",
        "registered_at",
        "bids_used",
        "spent_santim",
        "entry_fee_santim",
        "entry_ledger_entry_id",
        "status",
    },
    "bids": {
        "id",
        "drop_id",
        "seq",
        "user_id",
        "bid_number",
        "fee_santim",
        "paid_with",
        "ledger_entry_id",
        "free_token_id",
        "accepted_at",
        "deadline_after",
        "prev_hash",
        "hash",
        "handle",
    },  # B02 C9
    "bid_attempts": {
        "id",
        "drop_id",
        "user_id",
        "idempotency_key",
        "expected_bid_number",
        "outcome",
        "reason",
        "bid_id",
        "received_at",
        "decided_at",
        "client_meta",
        # B06 (migration 0004): the stored answer
        "request_hash",
        "status_code",
        "response_json",
    },
    "wallets": {"user_id", "balance_santim", "version"},
    "ledger_entries": {
        "id",
        "user_id",
        "type",
        "amount_santim",
        "balance_before_santim",
        "balance_after_santim",
        "ref_type",
        "ref_id",
        "idempotency_key",
        "created_at",
        "wallet_version",
        "reverses_entry_id",
    },
    "free_tokens": {
        "id",
        "user_id",
        "granted_at",
        "expires_at",
        "used_bid_id",
        "used_at",
        "voided_reason",
        "grant_day",  # B04 (migration 0002): daily grant key
        "restores_bid_id",  # B07 (migration 0005): the cancelled token bid it gives back
    },
    "topup_orders": {
        "id",
        "user_id",
        "amount_santim",
        "status",
        "telebirr_trade_no",
        "refunded_santim",
        "created_at",
        "paid_at",
        # B09 (migration 0006)
        "client_key",
        "request_hash",
        "credit_outcome",
        "paid_event_id",
        "next_check_at",
        "check_count",
        "refunds_blocked_at",  # 0007
        "check_lease_until",  # 0009 (B09b)
    },
    "payment_events": {
        "id",
        "source",
        "raw_body",
        "signature_valid",
        "merch_order_id",
        "received_at",
        "raw_bytes",  # B09
        "body_size",  # B09
        "body_sha256",  # 0007
        "reported_state",  # 0007
        "reported_amount_santim",  # 0007
    },
    # B09 (migration 0006): returns, refunds, finance cases, settlement
    "wallet_returns": {"id", "user_id", "amount_santim", "created_at"},
    "return_refunds": {
        "id",
        "kind",
        "return_id",
        "order_id",
        "user_id",
        "amount_santim",
        "status",
        "attempts",
        "next_attempt_at",
        "telebirr_refund_no",
        "failure_code",
        "reversal_entry_id",
        "created_at",
        "finished_at",
        # 0007
        "waiting_since",
        "reported_paid_at",
        "reported_paid_event_id",
        "answer_event_id",
        "answer_state",
        "answer_code",
    },
    "webhook_messages": {
        "route",
        "digest",
        "copies",
        "first_event_id",
        "processed_at",
        "created_at",
        "parsed_event_id",  # 0010 (B09d)
        "refused_at",  # 0010 (B09d)
    },
    "idempotency_claims": {"user_id", "key", "request_hash", "created_at"},
    "finance_cases": {"id", "kind", "subject_id", "user_id", "amount_santim", "code", "created_at"},
    "settlement_items": {
        "id",
        "kind",
        "subject_id",
        "amount_santim",
        "trade_no",
        "settled_on",
        "created_at",
    },
    "awards": {
        "drop_id",
        "winner_user_id",
        "winning_bid_id",
        "closed_at",
        "claim_deadline",
        "fulfilment_status",
        "delivery",
        "proof",
        "show_delivery_photo",  # B23c (0022): the winner's photo consent
        "public_photo_url",  # B23c (0022): the publishable delivery photo (stored, not published)
    },
    "prize_claims": {
        "drop_id",
        "recipient_name",
        "contact_phone",
        "status",
        "agreed_slot",
        "delivered_at",
        "proof",
        "updated_at",
        "round_started_at",  # 0011 (B10)
        "finished_at",
        "contact_purged_at",
        "name_typed",  # 0017 (B23d)
        "confirmed_at",
    },
    "claim_contact_attempts": {"id", "drop_id", "agent_id", "attempted_at", "outcome", "note"},
    "audit_log": {
        "id",
        "actor_type",
        "actor_id",
        "action",
        "entity",
        "entity_id",
        "data",
        "ip",
        "at",
        "prev_hash",
        "hash",
    },
    "outbox": {"id", "topic", "payload", "created_at", "published_at"},
    "feature_flags": {"key", "enabled", "clearance_ref", "approved_by", "changed_at"},
    "idempotency_keys": {"user_id", "key", "request_hash", "response_json", "status_code", "created_at"},
    "deployment": {"singleton", "env"},
    # B04 (migration 0002)
    "auth_sessions": {"id", "user_id", "created_at", "revoked_at", "revoke_reason"},
    "refresh_tokens": {"id", "session_id", "token_hash", "issued_at", "expires_at", "used_at"},
    # B05 (migration 0003)
    "admin_idempotency_keys": {
        "admin_id",
        "key",
        "request_hash",
        "response_json",
        "status_code",
        "created_at",
    },
    # B07 (migration 0005): two-admin approvals (drop commands, ADMIN_ADJUSTMENT)
    "admin_approvals": {
        "id",
        "kind",
        "drop_id",
        "user_id",
        "amount_santim",
        "reason",
        "requested_by",
        "requested_at",
        "expires_at",
        "status",
        "approved_by",
        "approved_at",
        "approval_note",
        "start_at",  # B25 (0023): a postpone's requested start
    },
    # B10 (migration 0011)
    "notifications": {
        "id",
        "user_id",
        "drop_id",
        "kind",
        "channel",
        "ref_id",
        "params",
        "marketing",
        "status",
        "skip_reason",
        "not_before",
        "expires_at",
        "lease_until",
        "lease_token",
        "tries",
        "last_error",
        "provider_ref",
        "created_at",
        "sent_at",
    },
    "notice_fanouts": {"drop_id", "kind", "done_at", "start_at"},  # B25 (0023): a reminder's start
    "notification_cursor": {"singleton", "outbox_id"},
    # B11 (migration 0012)
    "daily_roots": {"day", "root_hash", "drop_count", "published_at"},
    "daily_root_drops": {"day", "drop_id", "final_hash", "status", "ended_at"},
    "support_cases": {"id", "user_id", "category", "drop_id", "bid_ids", "message", "status", "created_at"},
    # B16 (migration 0014)
    "otp_numbers": {
        "phone_hash",
        "code_hash",
        "code_expires_at",
        "code_used_at",
        "resend_at",
        "wrong_tries",
        "locked_until",
        "replay_key_hash",
        "replay_body_hash",
        "replay_until",
        "replay_session_id",
        "replay_signup_token_id",
        "updated_at",
    },
    "otp_sends": {"id", "phone_hash", "net_hash", "sent_at"},
    # B22a (migration 0019): the inbox
    "inbox_notifications": {
        "id",
        "user_id",
        "drop_id",
        "type",
        "ref_id",
        "params",
        "seq",
        "created_at",
        "read_at",
    },
    "inbox_outbid_progress": {"drop_id", "seq", "updated_at"},
    # B34a (migration 0026): polls
    "polls": {
        "id",
        "title",
        "status",
        "opens_at",
        "ends_at",
        "opened_at",
        "closed_at",
        "created_by",
        "created_at",
    },
    "poll_options": {"id", "poll_id", "label", "position"},
    "poll_votes": {"poll_id", "option_id", "user_id", "created_at"},
    "signup_tokens": {
        "id",
        "token_hash",
        "phone_hash",
        "msisdn",
        "created_at",
        "expires_at",
        "used_at",
        "voided_at",
        "user_id",
        "replay_key_hash",
        "replay_body_hash",
        "replay_until",
        "replay_session_id",
    },
}

LEFTOVERS_SQL = """
SELECT
  (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r','S','i','v','m','p')
      AND c.relname <> 'alembic_version' AND c.relname <> 'alembic_version_pkc') AS rels,
  (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'public') AS funcs,
  (SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND NOT t.tgisinternal) AS trigs
"""


async def _query(url: str, sql: str) -> list[tuple[object, ...]]:
    engine = create_async_engine(url)
    async with engine.connect() as conn:
        rows = [tuple(r) for r in (await conn.execute(text(sql))).all()]
    await engine.dispose()
    return rows


def _columns(url: str) -> dict[str, set[str]]:
    rows = asyncio.run(
        _query(
            url, "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema='public'"
        )
    )
    out: dict[str, set[str]] = {}
    for table, column in rows:
        out.setdefault(str(table), set()).add(str(column))
    out.pop("alembic_version", None)
    return out


def test_upgrade_head_on_empty_db_and_schema_matches_tdd(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    assert _columns(db_urls.mig_db_migrator) == {}
    command.upgrade(cfg, "head")
    try:
        assert _columns(db_urls.mig_db_migrator) == EXPECTED_COLUMNS
        flags = asyncio.run(
            _query(db_urls.mig_db_migrator, "SELECT key, enabled FROM feature_flags ORDER BY key")
        )
        assert flags == [
            ("FREE_TOKENS_ENABLED", False),
            ("PAID_BIDDING_ENABLED", False),
            ("PRIZE_FULFILLMENT_ENABLED", False),
            ("TOPUP_ENABLED", False),
        ]
        assert asyncio.run(_query(db_urls.mig_db_migrator, "SELECT env FROM deployment")) == [("test",)]
    finally:
        command.downgrade(cfg, "base")


def test_downgrade_base_leaves_no_objects(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    assert asyncio.run(_query(db_urls.mig_db_migrator, LEFTOVERS_SQL)) == [(0, 0, 0)]


def test_upgrade_downgrade_upgrade_roundtrip(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    try:
        assert _columns(db_urls.mig_db_migrator) == EXPECTED_COLUMNS
    finally:
        command.downgrade(cfg, "base")


@pytest.mark.parametrize("env", [None, "", "prod", "Production"])
def test_upgrade_refuses_without_explicit_drop_env(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch, env: str | None
) -> None:
    """Security review B1: a migration that forgot DROP_ENV must not record 'dev' (TEST_CREDIT allowed)."""
    if env is None:
        monkeypatch.delenv("DROP_ENV", raising=False)
    else:
        monkeypatch.setenv("DROP_ENV", env)
    cfg = alembic_config(db_urls.mig_db_migrator)
    with pytest.raises(RuntimeError, match="DROP_ENV"):
        command.upgrade(cfg, "head")
    assert _columns(db_urls.mig_db_migrator) == {}


def test_upgrade_records_production(db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DROP_ENV", "production")
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, "head")
    try:
        assert asyncio.run(_query(db_urls.mig_db_migrator, "SELECT env FROM deployment")) == [("production",)]
    finally:
        command.downgrade(cfg, "base")


def test_offline_sql_mode_is_refused(db_urls: DbUrls) -> None:
    with pytest.raises(RuntimeError, match="online"):
        command.upgrade(alembic_config(db_urls.mig_db_migrator), "head", sql=True)
