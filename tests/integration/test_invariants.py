"""B03 criterion 5: zero violations on a seeded DB, and each kind of corruption is detected."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.money import Santim
from app.modules.invariants.interface import SQL_CHECKS, Violation, check_all
from app.modules.lifecycle.interface import CommandContext, apply_command, lock, write_command_audit
from app.modules.wallet.interface import LedgerType, RefType, credit, debit, get_balance
from app.shared.db import LIFECYCLE_LOCK_TIMEOUT_MS, db_now_ms, snapshot, tx
from app.shared.ids import uuid7
from tests._db import (
    ADMIN_A,
    ADMIN_B,
    DbUrls,
    admin_truncate,
    approved_adjustment,
    fail_return_refund,
    insert_paid_topup_order,
    insert_user,
    seed_paid_order,
)
from tools.seed import SeedSummary, seed

pytestmark = pytest.mark.slow


@pytest.fixture(autouse=True)
def _paid_flags(paid_flags_on: DbUrls) -> None:
    """ADR-009: these tests move ETB (BID_DEBIT / ENTRY_FEE_DEBIT), so the paid flags are switched ON."""


@pytest.fixture
async def seeded(app_engine: AsyncEngine) -> AsyncIterator[SeedSummary]:
    yield await seed(app_engine, env="test")


async def _kinds(engine: AsyncEngine) -> dict[str, Violation]:
    async with snapshot(engine) as conn:
        return {v.kind: v for v in await check_all(conn)}


async def _tamper(
    migrator: AsyncEngine, table: str, sql: str, params: dict[str, object] | None = None
) -> None:
    """Corrupt data as the owner, disabling the guard trigger where needed (on purpose).

    B04: `wallets` has the 0002 `wallets_follow_ledger` guard, so a projection is only corrupted like this.
    B05: `registrations` has the 0003 `registrations_write_guard` (entry fee link set once, counters grow).
    """
    async with migrator.begin() as conn:
        guards: dict[str, tuple[str, ...]] = {
            "ledger_entries": ("ledger_entries_append_only",),
            "bids": ("bids_append_only",),
            "audit_log": ("audit_log_append_only",),
            "wallets": ("wallets_follow_ledger",),
            "registrations": ("registrations_write_guard",),
            "drops": ("drops_terms_frozen", "drops_status_guard"),  # B07: the status guard (0005)
            "free_tokens": ("free_tokens_restore_link",),  # B07
            "admin_approvals": ("admin_approvals_write_guard",),  # B07
            "payment_events": ("payment_events_append_only",),  # B09
            "return_refunds": ("return_refunds_write_guard", "return_refunds_debit_at_commit"),  # B09
        }
        for trig in guards.get(table, ()):
            await conn.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {trig}"))
        await conn.execute(text(sql), params or {})
        for trig in guards.get(table, ()):
            await conn.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER {trig}"))


async def test_seeded_db_has_zero_violations(seeded: SeedSummary, readonly_engine: AsyncEngine) -> None:
    assert seeded.created and seeded.bids == 9
    assert await _kinds(readonly_engine) == {}


async def test_seed_is_idempotent(seeded: SeedSummary, app_engine: AsyncEngine) -> None:
    again = await seed(app_engine, env="test")
    assert not again.created
    async with app_engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM users"))).scalar_one() == 6


@pytest.mark.parametrize("env", ["staging", "production"])
async def test_seed_refuses_outside_dev_test(app_engine: AsyncEngine, env: str) -> None:
    with pytest.raises(RuntimeError, match="refuses"):
        await seed(app_engine, env=env)


async def test_seed_moves_money_through_the_ledger(seeded: SeedSummary, readonly_engine: AsyncEngine) -> None:
    async with readonly_engine.connect() as conn:
        rows = await conn.execute(text("SELECT type, count(*) FROM ledger_entries GROUP BY type"))
        types = {str(t): int(n) for t, n in rows}
        drops = {str(s): int(n) for s, n in await conn.execute(text("SELECT status, last_seq FROM drops"))}
    assert types == {"TEST_CREDIT": 6, "ENTRY_FEE_DEBIT": 2, "BID_DEBIT": 9}
    assert drops == {"SCHEDULED": 0, "LIVE": 6, "AWARDED": 3}


async def test_detects_corrupted_wallet_balance(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    u = seeded.users[0]
    await _tamper(
        migrator_engine,
        "wallets",
        "UPDATE wallets SET balance_santim = balance_santim + 1 WHERE user_id=:u",
        {"u": u},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"wallet_ledger_mismatch"}
    assert (
        found["wallet_ledger_mismatch"].sample_ids == (str(u),) and found["wallet_ledger_mismatch"].count == 1
    )


async def test_detects_bids_used_mismatch(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _tamper(
        migrator_engine,
        "registrations",
        "UPDATE registrations SET bids_used = bids_used + 1 WHERE drop_id = :d AND user_id = :u",
        {"d": seeded.drops["live"], "u": seeded.users[0]},
    )
    assert set(await _kinds(readonly_engine)) == {"bids_used_mismatch"}


async def test_detects_wrong_award_winner(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    d = seeded.drops["awarded"]
    await _tamper(
        migrator_engine,
        "awards",
        "UPDATE awards SET winning_bid_id = (SELECT id FROM bids "
        "WHERE drop_id = :d AND seq = 1) WHERE drop_id = :d",
        {"d": d},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"award_winner_wrong"} and found["award_winner_wrong"].sample_ids == (str(d),)


async def test_detects_bid_debit_without_bid(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _tamper(
        migrator_engine,
        "ledger_entries",
        "UPDATE ledger_entries SET ref_id = gen_random_uuid() "
        "WHERE id = (SELECT ledger_entry_id FROM bids WHERE seq = 1 LIMIT 1)",
    )
    assert set(await _kinds(readonly_engine)) == {"bid_debit_link"}


async def test_detects_broken_bid_hash_chain(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    d = seeded.drops["live"]
    # rewrite history: bid 3's time changes, its stored hash doesn't → recompute fails
    await _tamper(
        migrator_engine,
        "bids",
        "UPDATE bids SET accepted_at = accepted_at + interval '1 ms' WHERE drop_id = :d AND seq = 3",
        {"d": d},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"bid_hash_chain"} and found["bid_hash_chain"].sample_ids == (str(d),)


async def test_detects_bid_removed_from_chain(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    d = seeded.drops["live"]
    await _tamper(
        migrator_engine, "bids", "UPDATE bids SET seq = seq + 100 WHERE drop_id = :d AND seq = 6", {"d": d}
    )
    found = await _kinds(readonly_engine)
    assert {"bid_hash_chain", "drop_head_mismatch"} <= set(found)


async def test_detects_broken_audit_chain(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _tamper(
        migrator_engine, "audit_log", """UPDATE audit_log SET data = '{"status":"X"}' WHERE id = 1"""
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"audit_hash_chain"} and found["audit_hash_chain"].sample_ids == ("1",)


async def test_detects_ledger_before_after_gap(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine, clean_db: DbUrls
) -> None:
    """Deleting one entry and fixing the wallet to match still breaks the before/after chain."""
    u = seeded.users[0]
    async with migrator_engine.begin() as conn:
        await conn.execute(text("ALTER TABLE ledger_entries DISABLE TRIGGER ledger_entries_append_only"))
        await conn.execute(
            text("ALTER TABLE registrations DROP CONSTRAINT registrations_entry_ledger_entry_id_fkey")
        )
        await conn.execute(text("ALTER TABLE bids DROP CONSTRAINT bids_ledger_entry_id_fkey"))
        amount = (
            await conn.execute(
                text(
                    "DELETE FROM ledger_entries WHERE user_id=:u AND type='ENTRY_FEE_DEBIT' "
                    "RETURNING amount_santim"
                ),
                {"u": u},
            )
        ).scalar_one()
        await conn.execute(text("ALTER TABLE wallets DISABLE TRIGGER wallets_follow_ledger"))  # B04 guard
        await conn.execute(
            text("UPDATE wallets SET balance_santim = balance_santim - :a WHERE user_id=:u"),
            {"a": amount, "u": u},
        )
        await conn.execute(text("ALTER TABLE wallets ENABLE TRIGGER wallets_follow_ledger"))
        await conn.execute(text("ALTER TABLE ledger_entries ENABLE TRIGGER ledger_entries_append_only"))
    try:
        found = await _kinds(readonly_engine)
        assert "ledger_chain_gap" in found and found["ledger_chain_gap"].sample_ids == (str(u),)
        assert "wallet_ledger_mismatch" not in found  # the sum check alone would have missed this
    finally:
        await admin_truncate(clean_db.admin)
        async with migrator_engine.begin() as conn:
            await conn.execute(
                text(
                    "ALTER TABLE registrations ADD CONSTRAINT registrations_entry_ledger_entry_id_fkey "
                    "FOREIGN KEY (entry_ledger_entry_id) REFERENCES ledger_entries"
                )
            )
            await conn.execute(
                text(
                    "ALTER TABLE bids ADD CONSTRAINT bids_ledger_entry_id_fkey "
                    "FOREIGN KEY (ledger_entry_id) REFERENCES ledger_entries"
                )
            )


async def test_detects_entry_fee_mismatch(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _tamper(
        migrator_engine,
        "registrations",
        "UPDATE registrations SET entry_fee_santim = 500 WHERE drop_id = :d AND user_id = :u",
        {"d": seeded.drops["scheduled"], "u": seeded.users[0]},
    )
    # the ledger link breaks, and the registration no longer paid the drop's price (B05)
    assert set(await _kinds(readonly_engine)) == {"entry_fee_link", "entry_fee_wrong"}


async def test_balance_above_cap_is_a_warning(
    seeded: SeedSummary, app_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """A legitimate refund on a full wallet (plan K1), booked through the wallet API. B07: a dispute refund
    (a DROP_CANCEL_REFUND is legitimate only for a cancelled drop: `refund_without_cancel`)."""
    u = seeded.users[4]
    async with tx(app_engine) as conn:
        bid = (
            await conn.execute(
                text(
                    "SELECT ledger_entry_id, fee_santim, id FROM bids WHERE user_id = :u ORDER BY seq LIMIT 1"
                ),
                {"u": u},
            )
        ).one()
        room = 100_000 - await get_balance(conn, u)
        order = await insert_paid_topup_order(conn, u, room)
        await credit(conn, u, Santim(room), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, order, "top")
        await credit(
            conn,
            u,
            Santim(int(bid[1])),
            LedgerType.DISPUTE_REFUND,
            RefType.DISPUTE,
            uuid7(),
            f"refund:{bid[0]}",
            reverses=bid[0],
        )
    found = await _kinds(readonly_engine)
    assert set(found) == {"balance_above_cap"} and found["balance_above_cap"].severity == "warning"


def test_cap_literal_matches_core() -> None:
    from app.core.money import BALANCE_CAP_SANTIM

    assert f"balance_santim > {int(BALANCE_CAP_SANTIM)}" in SQL_CHECKS["balance_above_cap"][1]


def test_every_sql_check_has_a_detection_test() -> None:
    tested = {
        "wallet_ledger_mismatch",
        "ledger_chain_gap",
        "bids_used_mismatch",
        "award_winner_wrong",
        "bid_debit_link",
        "entry_fee_link",
        "drop_head_mismatch",
        "balance_above_cap",
        "bid_without_registration",
        "entry_fee_orphan",
        "reversal_mismatch",
        "bid_fee_wrong",
        "registration_spent_mismatch",
        "entry_fee_wrong",
        "free_token_link",
        # B07
        "award_missing",
        "close_time_wrong",
        "cancel_refund_missing",
        "postpone_refund_missing",
        "refund_without_cancel",
        "restored_token_link",
        "admin_adjustment_unapproved",
        # B09
        "topup_credit_missing",
        "paid_without_evidence",
        "refund_projection_mismatch",
        "refund_over_order",
        "return_total_mismatch",
        "return_debit_link",
        "return_reversal_missing",
        "refunded_and_reversed",
    }
    assert set(SQL_CHECKS) == tested


async def test_detects_entry_fee_different_from_the_drops(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """B05 money review M1: the drop's price changed after people paid (the 0003 freeze was bypassed)."""
    await _tamper(
        migrator_engine,
        "drops",
        "UPDATE drops SET entry_fee_santim = entry_fee_santim + 1000 WHERE id = :d",
        {"d": seeded.drops["scheduled"]},
    )
    assert set(await _kinds(readonly_engine)) == {"entry_fee_wrong"}


async def test_detects_bid_without_registration(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    d = seeded.drops["live"]
    async with migrator_engine.begin() as conn:
        await conn.execute(text("ALTER TABLE bids DISABLE TRIGGER bids_append_only"))
        await conn.execute(
            text("UPDATE bids SET user_id = :u5 WHERE drop_id = :d AND seq = 1"),
            {"u5": seeded.users[5], "d": d},
        )
        await conn.execute(text("ALTER TABLE bids ENABLE TRIGGER bids_append_only"))
    found = await _kinds(readonly_engine)
    assert "bid_without_registration" in found


async def test_detects_paid_registration_deleted(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    async with migrator_engine.begin() as conn:
        await conn.execute(text("ALTER TABLE registrations DISABLE TRIGGER registrations_paid_delete_guard"))
        await conn.execute(
            text("DELETE FROM registrations WHERE drop_id = :d AND user_id = :u"),
            {"d": seeded.drops["scheduled"], "u": seeded.users[0]},
        )
        await conn.execute(text("ALTER TABLE registrations ENABLE TRIGGER registrations_paid_delete_guard"))
    assert set(await _kinds(readonly_engine)) == {"entry_fee_orphan"}


async def test_detects_refunded_status_without_refund(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _tamper(
        migrator_engine,
        "registrations",
        "UPDATE registrations SET status = 'REFUNDED' WHERE drop_id = :d AND user_id = :u",
        {"d": seeded.drops["scheduled"], "u": seeded.users[1]},
    )
    assert set(await _kinds(readonly_engine)) == {"entry_fee_orphan"}


async def test_detects_reversal_of_someone_elses_debit(
    seeded: SeedSummary, app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    u0, u1 = seeded.users[0], seeded.users[1]
    async with tx(app_engine) as conn:
        rows = {}
        for u in (u0, u1):
            rows[u] = (
                await conn.execute(
                    text(
                        "SELECT id, ledger_entry_id, fee_santim FROM bids "
                        "WHERE user_id = :u ORDER BY seq LIMIT 1"
                    ),
                    {"u": u},
                )
            ).one()
        _, entry_id, fee = rows[u0]
        refund = await credit(  # B07: a dispute refund (the drop isn't cancelled: refund_without_cancel)
            conn,
            u0,
            Santim(int(fee)),
            LedgerType.DISPUTE_REFUND,
            RefType.DISPUTE,
            uuid7(),
            "refund:x",
            reverses=entry_id,
        )
    await _tamper(
        migrator_engine,
        "ledger_entries",
        "UPDATE ledger_entries SET reverses_entry_id = :o WHERE id = :r",
        {"o": rows[u1][1], "r": refund.id},
    )
    assert set(await _kinds(readonly_engine)) == {"reversal_mismatch"}


async def test_detects_bid_fee_off_the_ladder(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _tamper(
        migrator_engine,
        "drops",
        "UPDATE drops SET fee_ladder_santim[1] = fee_ladder_santim[1] + 100 WHERE id = :d",
        {"d": seeded.drops["live"]},
    )
    assert set(await _kinds(readonly_engine)) == {"bid_fee_wrong"}


async def test_detects_registration_spent_mismatch(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _tamper(
        migrator_engine,
        "registrations",
        "UPDATE registrations SET spent_santim = spent_santim + 1 WHERE drop_id = :d AND user_id = :u",
        {"d": seeded.drops["live"], "u": seeded.users[0]},
    )
    assert set(await _kinds(readonly_engine)) == {"registration_spent_mismatch"}


async def test_invariants_cli_exit_codes(
    seeded: SeedSummary, migrator_engine: AsyncEngine, clean_db: DbUrls
) -> None:
    from tools.invariants import run

    assert await run(clean_db.readonly) == 0
    await _tamper(migrator_engine, "wallets", "UPDATE wallets SET balance_santim = balance_santim + 1")
    assert await run(clean_db.readonly) == 1


async def test_detects_free_token_used_by_someone_elses_or_a_balance_bid(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """B06 money review L5: a token marked used by a BALANCE bid (or another user's bid)."""
    async with migrator_engine.begin() as conn:
        bid = (
            await conn.execute(
                text("SELECT id, accepted_at FROM bids WHERE drop_id = :d AND seq = 1"),
                {"d": seeded.drops["live"]},
            )
        ).one()
        await conn.execute(
            text(
                "INSERT INTO free_tokens (id, user_id, granted_at, expires_at, used_bid_id, used_at) "
                "VALUES (gen_random_uuid(), :u, :g, :e, :b, :t)"
            ),
            {
                "u": seeded.users[5],
                "b": bid.id,
                "t": bid.accepted_at,
                "g": bid.accepted_at - timedelta(days=1),
                "e": bid.accepted_at + timedelta(days=30),
            },
        )
    assert set(await _kinds(readonly_engine)) == {"free_token_link"}


async def test_detects_bid_accepted_out_of_time_order(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """B06 concurrency review M1: a consistent chain (hashes recomputed) whose seq 2 was accepted before
    seq 1, as a bid that read the clock before waiting on the drop lock would be."""
    from app.core.hashchain import hn, iso_ms

    drop = seeded.drops["live"]
    async with migrator_engine.begin() as conn:
        await conn.execute(text("ALTER TABLE bids DISABLE TRIGGER bids_append_only"))
        rows = list(
            await conn.execute(
                text(
                    "SELECT b.id, b.seq, b.handle, b.bid_number, b.accepted_at, d.genesis_hash FROM bids b "
                    "JOIN drops d ON d.id = b.drop_id WHERE b.drop_id = :d ORDER BY b.seq"
                ),
                {"d": drop},
            )
        )
        prev = bytes(rows[0].genesis_hash).hex()
        for row in rows:
            at = row.accepted_at
            if row.seq == 2:
                at = rows[0].accepted_at - timedelta(seconds=1)
            digest = hn(prev, str(drop), row.seq, row.handle, row.bid_number, iso_ms(at))
            await conn.execute(
                text("UPDATE bids SET accepted_at = :at, prev_hash = :p, hash = :h WHERE id = :id"),
                {"at": at, "p": bytes.fromhex(prev), "h": bytes.fromhex(digest), "id": row.id},
            )
            prev = digest
        await conn.execute(text("ALTER TABLE bids ENABLE TRIGGER bids_append_only"))
    await _tamper(
        migrator_engine,
        "drops",
        "UPDATE drops SET last_bid_hash = :h WHERE id = :d",
        {"h": bytes.fromhex(prev), "d": drop},
    )
    assert set(await _kinds(readonly_engine)) == {"bid_hash_chain"}


# ------------------------------------------------------------------ B07: the engine's invariants
async def test_detects_awarded_drop_without_award(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _tamper(
        migrator_engine, "awards", "DELETE FROM awards WHERE drop_id = :d", {"d": seeded.drops["awarded"]}
    )
    assert set(await _kinds(readonly_engine)) == {"award_missing"}


async def test_detects_close_time_off_the_deadline(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _tamper(
        migrator_engine,
        "drops",
        "UPDATE drops SET closed_at = closed_at + interval '1 second' WHERE id = :d",
        {"d": seeded.drops["awarded"]},
    )
    assert set(await _kinds(readonly_engine)) == {"close_time_wrong"}


async def test_detects_cancel_without_refunds(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _tamper(
        migrator_engine,
        "drops",
        "UPDATE drops SET status = 'CANCELLED', cancel_reason = 'tampered cancel' WHERE id = :d",
        {"d": seeded.drops["live"]},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"cancel_refund_missing"} and found["cancel_refund_missing"].sample_ids == (
        str(seeded.drops["live"]),
    )


async def test_detects_postpone_without_refunds(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _tamper(
        migrator_engine,
        "drops",
        "UPDATE drops SET status = 'POSTPONED' WHERE id = :d",
        {"d": seeded.drops["scheduled"]},
    )
    assert set(await _kinds(readonly_engine)) == {"postpone_refund_missing"}


async def test_detects_cancel_refund_of_a_running_drop(
    seeded: SeedSummary, app_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """A correctly mirrored DROP_CANCEL_REFUND, but the drop was never cancelled: money handed out."""
    async with tx(app_engine) as conn:
        bid = (
            await conn.execute(
                text("SELECT id, ledger_entry_id, fee_santim, user_id FROM bids WHERE drop_id = :d LIMIT 1"),
                {"d": seeded.drops["live"]},
            )
        ).one()
        await credit(
            conn,
            bid.user_id,
            Santim(int(bid.fee_santim)),
            LedgerType.DROP_CANCEL_REFUND,
            RefType.BID,
            bid.id,
            f"refund:{bid.ledger_entry_id}",
            reverses=bid.ledger_entry_id,
        )
    assert set(await _kinds(readonly_engine)) == {"refund_without_cancel"}


async def test_detects_restored_token_for_a_paid_bid(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    async with migrator_engine.connect() as conn:
        bid = (
            await conn.execute(
                text("SELECT id, user_id FROM bids WHERE drop_id = :d LIMIT 1"), {"d": seeded.drops["live"]}
            )
        ).one()
    await _tamper(
        migrator_engine,
        "free_tokens",
        "INSERT INTO free_tokens (id, user_id, granted_at, expires_at, restores_bid_id) "
        "VALUES (:id, :u, clock_timestamp(), clock_timestamp() + interval '30 days', :b)",
        {"id": uuid7(), "u": bid.user_id, "b": bid.id},
    )
    assert set(await _kinds(readonly_engine)) == {"restored_token_link"}


# ------------------------------------------------------------------ B07 reviews
async def _cancel(app_engine: AsyncEngine, drop_id: uuid.UUID) -> None:
    """Cancel a drop the way the second admin's approval does (refunds, tokens, audit), without the API."""
    async with tx(app_engine, lock_timeout_ms=LIFECYCLE_LOCK_TIMEOUT_MS) as conn:
        drop = await lock(conn, drop_id)
        now = await db_now_ms(conn)
        ctx = CommandContext(uuid.uuid4(), ADMIN_A, ADMIN_B, "the supplier could not deliver", "approved")
        result = await apply_command(conn, "cancel", drop, now, ctx)
        await write_command_audit(conn, drop_id, ctx, result)


async def test_detects_spend_refund_naming_another_ref(
    seeded: SeedSummary, app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """Money review: a refund mirrors its debit's ref too, so it names the same bid or drop."""
    await _cancel(app_engine, seeded.drops["live"])
    assert await _kinds(readonly_engine) == {}
    await _tamper(
        migrator_engine,
        "ledger_entries",
        "UPDATE ledger_entries SET ref_id = gen_random_uuid() WHERE id = (SELECT r.id FROM ledger_entries r "
        "JOIN bids b ON b.ledger_entry_id = r.reverses_entry_id WHERE r.type = 'DROP_CANCEL_REFUND' "
        "AND b.drop_id = :d LIMIT 1)",
        {"d": seeded.drops["live"]},
    )
    assert set(await _kinds(readonly_engine)) == {"reversal_mismatch"}


async def test_detects_entry_fee_refund_for_a_running_drop_naming_a_cancelled_one(
    seeded: SeedSummary, app_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """Money review: `refund_without_cancel` finds the drop through the refunded debit, not the refund's own
    ref, so a refund of a SCHEDULED drop's entry fee that names a cancelled drop is still caught."""
    await _cancel(app_engine, seeded.drops["live"])
    async with tx(app_engine) as conn:
        debit = (
            await conn.execute(
                text(
                    "SELECT l.id, l.user_id, l.amount_santim FROM registrations r "
                    "JOIN ledger_entries l ON l.id = r.entry_ledger_entry_id WHERE r.drop_id = :d LIMIT 1"
                ),
                {"d": seeded.drops["scheduled"]},
            )
        ).one()
        await credit(
            conn,
            debit.user_id,
            Santim(-int(debit.amount_santim)),
            LedgerType.ENTRY_FEE_REFUND,
            RefType.REGISTRATION,
            seeded.drops["live"],  # the cancelled drop
            f"refund:{debit.id}",
            reverses=debit.id,
        )
    assert set(await _kinds(readonly_engine)) == {
        "refund_without_cancel",
        "reversal_mismatch",
        "entry_fee_orphan",
    }


async def test_detects_admin_adjustment_without_a_matching_approval(
    seeded: SeedSummary, app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """Money review: rows from before migration 0005, or written with its trigger off, are caught nightly."""
    async with tx(app_engine) as conn:
        user = uuid.UUID(await insert_user(conn))
        approval = await approved_adjustment(conn, user, 500)
        await credit(conn, user, Santim(500), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, approval, "adj:1")
    assert await _kinds(readonly_engine) == {}
    await _tamper(
        migrator_engine,
        "admin_approvals",
        "UPDATE admin_approvals SET amount_santim = 900 WHERE id = :id",
        {"id": approval},
    )
    assert set(await _kinds(readonly_engine)) == {"admin_adjustment_unapproved"}


# ---------------------------------------------------------------- B09: payments
async def _returning(engine: AsyncEngine) -> dict[str, uuid.UUID]:
    """A healthy history: a credited ETB 50 top-up and a return of ETB 30 from it, queued and debited."""
    ids = {"return": uuid7(), "refund": uuid7()}
    async with tx(engine) as conn:
        user = uuid.UUID(await insert_user(conn))
        order = await insert_paid_topup_order(conn, user, 5000)
        await credit(
            conn, user, Santim(5000), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, order, f"topup:{order}"
        )
        await conn.execute(
            text("INSERT INTO wallet_returns (id, user_id, amount_santim) VALUES (:id, :u, 3000)"),
            {"id": ids["return"], "u": user},
        )
        await conn.execute(
            text(
                "INSERT INTO return_refunds (id, kind, return_id, order_id, user_id, amount_santim) "
                "VALUES (:id, 'RETURN', :r, :o, :u, 3000)"
            ),
            {"id": ids["refund"], "r": ids["return"], "o": order, "u": user},
        )
        entry = await debit(
            conn,
            user,
            Santim(3000),
            LedgerType.RETURN_TO_TELEBIRR_DEBIT,
            RefType.RETURN,
            ids["refund"],
            f"return:{ids['refund']}",
        )
    return {**ids, "user": user, "order": order, "debit": entry.id}


async def _case(engine: AsyncEngine, kind: str, subject: uuid.UUID) -> None:
    async with tx(engine) as conn:
        await conn.execute(
            text("INSERT INTO finance_cases (id, kind, subject_id) VALUES (:id, :k, :s)"),
            {"id": uuid7(), "k": kind, "s": subject},
        )


async def test_healthy_return_has_no_violations(
    app_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _returning(app_engine)
    assert await _kinds(readonly_engine) == {}


async def test_detects_paid_order_without_credit(
    app_engine: AsyncEngine, clean_db: DbUrls, readonly_engine: AsyncEngine
) -> None:
    async with tx(app_engine) as conn:
        user = await insert_user(conn)
    await seed_paid_order(clean_db, user, 1000)  # 0007 refuses it: as if written with the guard off
    assert set(await _kinds(readonly_engine)) == {"topup_credit_missing"}


async def test_detects_over_cap_order_without_refund(
    app_engine: AsyncEngine, clean_db: DbUrls, readonly_engine: AsyncEngine
) -> None:
    async with tx(app_engine) as conn:
        user = await insert_user(conn)
    await seed_paid_order(clean_db, user, 1000, outcome="OVER_CAP")
    assert set(await _kinds(readonly_engine)) == {"topup_credit_missing"}


async def test_detects_paid_without_evidence(
    app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _returning(app_engine)
    await _tamper(migrator_engine, "payment_events", "UPDATE payment_events SET signature_valid = false")
    assert set(await _kinds(readonly_engine)) == {"paid_without_evidence"}


@pytest.mark.parametrize(
    "change", ["reported_state = 'FAILED'", "reported_amount_santim = 4999", "reported_state = NULL"]
)
async def test_detects_paid_on_evidence_that_says_otherwise(
    app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine, change: str
) -> None:
    await _returning(app_engine)
    await _tamper(migrator_engine, "payment_events", f"UPDATE payment_events SET {change}")
    assert set(await _kinds(readonly_engine)) == {"paid_without_evidence"}


async def test_detects_refund_projection_mismatch(
    app_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    ids = await _returning(app_engine)
    async with tx(app_engine) as conn:
        await conn.execute(
            text("UPDATE topup_orders SET refunded_santim = 100 WHERE id = :o"), {"o": ids["order"]}
        )
    assert set(await _kinds(readonly_engine)) == {"refund_projection_mismatch"}


async def test_detects_refund_over_order(
    app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    ids = await _returning(app_engine)
    await _tamper(
        migrator_engine,
        "return_refunds",
        "UPDATE return_refunds SET amount_santim = 5001 WHERE id = :id",
        {"id": ids["refund"]},
    )
    found = set(await _kinds(readonly_engine))
    assert found == {"refund_over_order", "return_total_mismatch", "return_debit_link"}


async def test_detects_return_without_refunds(app_engine: AsyncEngine, readonly_engine: AsyncEngine) -> None:
    ids = await _returning(app_engine)
    async with tx(app_engine) as conn:
        await conn.execute(
            text("INSERT INTO wallet_returns (id, user_id, amount_santim) VALUES (:id, :u, 700)"),
            {"id": uuid7(), "u": ids["user"]},
        )
    assert set(await _kinds(readonly_engine)) == {"return_total_mismatch"}


async def test_detects_refund_without_debit(
    app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    ids = await _returning(app_engine)
    return_id = uuid7()
    async with tx(app_engine) as conn:
        await conn.execute(
            text("INSERT INTO wallet_returns (id, user_id, amount_santim) VALUES (:id, :u, 700)"),
            {"id": return_id, "u": ids["user"]},
        )
    await _tamper(  # 0007 refuses it at commit: as if written with the guard off
        migrator_engine,
        "return_refunds",
        "INSERT INTO return_refunds (id, kind, return_id, order_id, user_id, amount_santim) "
        "VALUES (:id, 'RETURN', :r, :o, :u, 700)",
        {"id": uuid7(), "r": return_id, "o": ids["order"], "u": ids["user"]},
    )
    assert set(await _kinds(readonly_engine)) == {"return_debit_link"}


async def test_detects_failed_refund_without_reversal(
    app_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    ids = await _returning(app_engine)
    async with tx(app_engine) as conn:
        await fail_return_refund(conn, ids["refund"])
    assert set(await _kinds(readonly_engine)) == {"return_reversal_missing"}
    await _case(app_engine, "REVERSAL_BLOCKED", ids["refund"])  # waiting for room (plan D23) is not a bug
    assert await _kinds(readonly_engine) == {}


async def test_detects_unlinked_reversal_and_double_payment(
    app_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    ids = await _returning(app_engine)
    async with tx(app_engine) as conn:
        await fail_return_refund(conn, ids["refund"])
        back = await credit(
            conn,
            ids["user"],
            Santim(3000),
            LedgerType.RETURN_REVERSAL,
            RefType.RETURN,
            ids["refund"],
            f"return-reversal:{ids['refund']}",
            reverses=ids["debit"],
        )
    assert "return_debit_link" in await _kinds(readonly_engine)  # booked, but the refund doesn't say so
    async with tx(app_engine) as conn:
        await conn.execute(
            text("UPDATE return_refunds SET reversal_entry_id = :e WHERE id = :id"),
            {"e": back.id, "id": ids["refund"]},
        )
    assert await _kinds(readonly_engine) == {}
    await _case(app_engine, "REFUND_AFTER_FAILURE", ids["refund"])  # telebirr says it paid it too
    assert set(await _kinds(readonly_engine)) == {"refunded_and_reversed"}
