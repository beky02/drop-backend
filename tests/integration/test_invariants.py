"""B03 criterion 5: zero violations on a seeded DB, and each kind of corruption is detected."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.core.clock import Phase
from app.core.hashchain import h0, iso_ms
from app.core.money import Santim
from app.core.schedule import PHASE_KINDS
from app.modules.drops.interface import live_view
from app.modules.invariants.interface import SQL_CHECKS, Violation, check_all
from app.modules.lifecycle.interface import CommandContext, apply_command, lock, write_command_audit
from app.modules.wallet.interface import LedgerType, RefType, credit, get_balance
from app.shared.db import LIFECYCLE_LOCK_TIMEOUT_MS, db_now_ms, snapshot, sqlstate_of, tx
from app.shared.ids import uuid7
from tests._db import (
    ADMIN_A,
    ADMIN_B,
    DbUrls,
    admin_truncate,
    approved_adjustment,
    insert_paid_topup_order,
    insert_user,
    seed_paid_order,
)
from tests._drops import REFUND_GUARD, as_migrator_without, legacy_gate_postpone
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
            "awards": ("awards_guard",),  # B10 (0011)
        }
        for trig in guards.get(table, ()):
            await conn.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {trig}"))
        await conn.execute(text(sql), params or {})
        for trig in guards.get(table, ()):
            await conn.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER {trig}"))


async def test_seeded_db_has_zero_violations(seeded: SeedSummary, readonly_engine: AsyncEngine) -> None:
    assert seeded.created and seeded.bids == 9
    assert await _kinds(readonly_engine) == {}


async def test_seeded_drops_store_kinds_and_keep_their_genesis(
    seeded: SeedSummary, readonly_engine: AsyncEngine
) -> None:
    """B26b: `make seed` stores each phase's kind beside `from_s` / `reset_s`; `hash_0` never takes it (the
    genesis hash is of `[[fromS,resetS],…]`), and the live view serves the stored kinds."""
    async with readonly_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT id, start_at, fee_ladder_santim, phases, genesis_hash FROM drops "
                    "WHERE id = ANY(:ids)"
                ),
                {"ids": list(seeded.drops.values())},
            )
        ).all()
        live = await live_view(conn, seeded.drops["live"])
    assert len(rows) == len(seeded.drops) and any(r.genesis_hash is not None for r in rows)
    for row in rows:
        stored = json.loads(row.phases) if isinstance(row.phases, str) else row.phases
        assert [p["kind"] for p in stored] == list(PHASE_KINDS)
        if row.genesis_hash is not None:
            phases = tuple(Phase(p["from_s"], p["reset_s"]) for p in stored)
            ladder = [Santim(int(f)) for f in row.fee_ladder_santim]
            assert bytes(row.genesis_hash).hex() == h0(str(row.id), iso_ms(row.start_at), ladder, phases)
    assert live is not None and live.phase_kinds == PHASE_KINDS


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
    # B12c: the drop's bid `last_seq` is gone, so its deadline can't be its last bid's
    assert {"bid_hash_chain", "drop_head_mismatch", "deadline_not_last_bid"} <= set(found)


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


async def test_detects_claim_status_mismatch(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    d = seeded.drops["awarded"]
    await _tamper(
        migrator_engine,
        "awards",
        "UPDATE awards SET fulfilment_status = 'CLAIMED' WHERE drop_id = :d",
        {"d": d},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"claim_status_mismatch"} and found["claim_status_mismatch"].sample_ids == (str(d),)


async def test_award_unclaimed_past_deadline_is_a_warning(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    d = seeded.drops["awarded"]
    await _tamper(
        migrator_engine,
        "awards",
        "UPDATE awards SET claim_deadline = clock_timestamp() - interval '2 hours' WHERE drop_id = :d",
        {"d": d},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"award_unclaimed_past_deadline"}
    assert found["award_unclaimed_past_deadline"].severity == "warning"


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
        "moved_drop_postponed",  # B25 (B12c: was `moved_drop_gated`)
        "postponed_without_gate",  # B25a
        "refund_without_cancel",
        "restored_token_link",
        "admin_adjustment_unapproved",
        # B09
        "topup_credit_missing",
        "paid_without_evidence",
        # B09g (topup_waiting_with_room: also test_b09g_no_returns.py)
        "money_out",
        "topup_waiting_with_room",
        "topup_credited_after_refund",  # tested in test_b09g_no_returns.py
        # B10
        "claim_status_mismatch",
        "award_unclaimed_past_deadline",
        # B11 (tested in test_invariants_b11.py)
        "cancel_unaudited",
        "ledger_time_backwards",
        # B12c
        "spend_counter_mismatch",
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
    # B12c: its entry fee has no `registered_at` left to be charged at, so the user's counters hold a spend
    # the ledger can't place (`spend_counter_mismatch`)
    assert set(await _kinds(readonly_engine)) == {"entry_fee_orphan", "spend_counter_mismatch"}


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
    # B11: the ladder is hashed into the genesis, so the public verifier would fail too
    assert set(await _kinds(readonly_engine)) == {"bid_fee_wrong", "genesis_mismatch"}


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
    # B11: a cancel written by SQL has no `drop.cancelled` audit row either, so it would be in no daily root
    assert set(found) == {"cancel_refund_missing", "cancel_unaudited"}
    assert found["cancel_refund_missing"].sample_ids == (str(seeded.drops["live"]),)


async def test_detects_postpone_without_refunds(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _tamper(
        migrator_engine,
        "drops",
        "UPDATE drops SET status = 'POSTPONED' WHERE id = :d",
        {"d": seeded.drops["scheduled"]},
    )
    # B25a: set by SQL, with no funding gate's audit row, it is also `postponed_without_gate`
    assert set(await _kinds(readonly_engine)) == {"postpone_refund_missing", "postponed_without_gate"}


async def test_an_old_gate_postpone_is_clean(
    seeded: SeedSummary, app_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """B25a: a drop the old funding gate postponed (POSTPONED, entries refunded, its ENGINE `drop.postponed`
    audit row: what staging's old rows hold) passes every invariant, `postponed_without_gate` included."""
    await legacy_gate_postpone(app_engine, seeded.drops["scheduled"])
    assert await _kinds(readonly_engine) == {}


async def test_detects_a_moved_drop_that_was_postponed(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """B25: a drop an admin moved is never POSTPONED (O6: its entries carry over). B25a: with the funding gate
    gone a moved drop's gate is never settled (`funding_checked_at` NULL), and that alone is clean. B12c: the
    kind is `moved_drop_postponed` (it was `moved_drop_gated`)."""
    await _tamper(
        migrator_engine,
        "drops",
        "UPDATE drops SET start_at = start_at + interval '1 day', postponed_from_start_at = start_at, "
        "funding_checked_at = NULL WHERE id = :d",
        {"d": seeded.drops["scheduled"]},
    )
    assert await _kinds(readonly_engine) == {}
    await _tamper(
        migrator_engine,
        "drops",
        "UPDATE drops SET status = 'POSTPONED' WHERE id = :d",
        {"d": seeded.drops["scheduled"]},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"moved_drop_postponed", "postpone_refund_missing", "postponed_without_gate"}
    assert found["moved_drop_postponed"].sample_ids == (str(seeded.drops["scheduled"]),)


async def _refused_then_forged(
    app_engine: AsyncEngine, book: Callable[[AsyncConnection], Awaitable[object]]
) -> None:
    """B25d: 0024 refuses this refund as the app role (23514); the invariant still has to catch it in rows
    from before 0024 or written with its trigger off, so it is then forged as the migrator (trigger off)."""
    with pytest.raises(DBAPIError) as refused:
        async with tx(app_engine) as conn:
            await book(conn)
    assert sqlstate_of(refused.value) == "23514", refused.value
    assert "is booked only for a cancelled drop" in str(refused.value.orig)  # 0024's, not another guard's
    async with as_migrator_without(app_engine, REFUND_GUARD) as conn:
        await book(conn)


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

    async def book(conn: AsyncConnection) -> object:
        return await credit(
            conn,
            bid.user_id,
            Santim(int(bid.fee_santim)),
            LedgerType.DROP_CANCEL_REFUND,
            RefType.BID,
            bid.id,
            f"refund:{bid.ledger_entry_id}",
            reverses=bid.ledger_entry_id,
        )

    await _refused_then_forged(app_engine, book)
    # B12c: booked with `credit`, not `refund_spend`, so the bid's limit room wasn't given back: its counters
    # still hold a spend the ledger says was refunded (`spend_counter_mismatch`)
    assert set(await _kinds(readonly_engine)) == {"refund_without_cancel", "spend_counter_mismatch"}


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

    async def book(conn: AsyncConnection) -> object:
        return await credit(
            conn,
            debit.user_id,
            Santim(-int(debit.amount_santim)),
            LedgerType.ENTRY_FEE_REFUND,
            RefType.REGISTRATION,
            seeded.drops["live"],  # the cancelled drop
            f"refund:{debit.id}",
            reverses=debit.id,
        )

    await _refused_then_forged(app_engine, book)
    assert set(await _kinds(readonly_engine)) == {
        "refund_without_cancel",
        "reversal_mismatch",
        "entry_fee_orphan",
        "spend_counter_mismatch",  # B12c: a refund booked with `credit` gave no limit room back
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


async def _paid(engine: AsyncEngine) -> dict[str, uuid.UUID]:
    """A top-up of ETB 50, paid and credited."""
    async with tx(engine) as conn:
        user = uuid.UUID(await insert_user(conn))
        order = await insert_paid_topup_order(conn, user, 5000)
        await credit(
            conn, user, Santim(5000), LedgerType.TOPUP_CREDIT, RefType.TOPUP_ORDER, order, f"topup:{order}"
        )
    return {"user": user, "order": order}


async def _unguarded(urls: DbUrls, *statements: str) -> None:
    """As if written with every trigger off (the superuser, replica role)."""
    engine = create_async_engine(urls.admin)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            for sql in statements:
                await conn.execute(text(sql))
    finally:
        await engine.dispose()


async def test_healthy_topup_has_no_violations(app_engine: AsyncEngine, readonly_engine: AsyncEngine) -> None:
    await _paid(app_engine)
    assert await _kinds(readonly_engine) == {}


async def test_detects_paid_order_without_credit(
    app_engine: AsyncEngine, clean_db: DbUrls, readonly_engine: AsyncEngine
) -> None:
    async with tx(app_engine) as conn:
        user = await insert_user(conn)
    await seed_paid_order(clean_db, user, 1000)  # 0008 refuses it: as if written with the guard off
    assert set(await _kinds(readonly_engine)) == {"topup_credit_missing"}


async def test_detects_waiting_order_that_was_credited(
    app_engine: AsyncEngine, clean_db: DbUrls, readonly_engine: AsyncEngine
) -> None:
    ids = await _paid(app_engine)
    await _unguarded(
        clean_db, f"UPDATE topup_orders SET credit_outcome = 'WAITING' WHERE id = '{ids['order']}'"
    )
    assert set(await _kinds(readonly_engine)) == {"topup_credit_missing"}


async def test_detects_waiting_payment_that_has_room(
    app_engine: AsyncEngine, clean_db: DbUrls, readonly_engine: AsyncEngine
) -> None:
    async with tx(app_engine) as conn:
        user = await insert_user(conn)
        order = await insert_paid_topup_order(conn, user, 1000, outcome="WAITING")
    assert await _kinds(readonly_engine) == {}  # just paid: the worker has a few minutes
    await _unguarded(
        clean_db, f"UPDATE topup_orders SET paid_at = paid_at - interval '6 minutes' WHERE id = '{order}'"
    )
    assert set(await _kinds(readonly_engine)) == {"topup_waiting_with_room"}


async def test_detects_paid_without_evidence(
    app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    await _paid(app_engine)
    await _tamper(migrator_engine, "payment_events", "UPDATE payment_events SET signature_valid = false")
    assert set(await _kinds(readonly_engine)) == {"paid_without_evidence"}


@pytest.mark.parametrize(
    "change", ["reported_state = 'FAILED'", "reported_amount_santim = 4999", "reported_state = NULL"]
)
async def test_detects_paid_on_evidence_that_says_otherwise(
    app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine, change: str
) -> None:
    await _paid(app_engine)
    await _tamper(migrator_engine, "payment_events", f"UPDATE payment_events SET {change}")
    assert set(await _kinds(readonly_engine)) == {"paid_without_evidence"}


@pytest.mark.parametrize("table", ["wallet_returns", "return_refunds", "refunded_santim"])
async def test_detects_money_out(
    app_engine: AsyncEngine, clean_db: DbUrls, readonly_engine: AsyncEngine, table: str
) -> None:
    """ADR-016: a row in a retired table, or a refunded amount (its CHECK dropped), is money out."""
    ids = await _paid(app_engine)
    user, order = ids["user"], ids["order"]
    check = "topup_orders_no_money_out"
    wrongs = {
        "wallet_returns": [
            "INSERT INTO wallet_returns (id, user_id, amount_santim) "
            f"VALUES (gen_random_uuid(), '{user}', 700)"
        ],
        "return_refunds": [
            "INSERT INTO return_refunds (id, kind, order_id, user_id, amount_santim) "
            f"VALUES (gen_random_uuid(), 'OVER_CAP', '{order}', '{user}', 5000)"
        ],
        "refunded_santim": [
            f"ALTER TABLE topup_orders DROP CONSTRAINT {check}",
            f"UPDATE topup_orders SET refunded_santim = 100 WHERE id = '{order}'",
        ],
    }
    await _unguarded(clean_db, *wrongs[table])
    try:
        assert set(await _kinds(readonly_engine)) == {"money_out"}
    finally:
        if table == "refunded_santim":
            await _unguarded(
                clean_db,
                f"UPDATE topup_orders SET refunded_santim = 0 WHERE id = '{order}'",
                f"ALTER TABLE topup_orders ADD CONSTRAINT {check} "
                "CHECK (refunded_santim = 0 AND refunds_blocked_at IS NULL)",
            )


# ------------------------------------------------------------------ B12c part A
# `spend_counter_mismatch` (B12 money review F6) and `deadline_not_last_bid` (B12 concurrency review L6)
async def _day_and_month(engine: AsyncEngine, user: object) -> tuple[str, str]:
    """A user's latest day and month counter rows that hold a spend. The seed's charges for a user fall on
    one Addis day, or two when the seed ran within 2 min 40 s after an Addis midnight (the live bids before
    it)."""
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT period FROM spend_counters WHERE user_id = :u AND spent_santim > 0 ORDER BY period"),
            {"u": user},
        )
        periods = [str(p) for (p,) in rows]
    days, months = [p for p in periods if p.startswith("D:")], [p for p in periods if p.startswith("M:")]
    return days[-1], months[-1]


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE spend_counters SET spent_santim = spent_santim + 1 WHERE user_id = :u AND period = :p",
        "UPDATE spend_counters SET spent_santim = spent_santim - 1 WHERE user_id = :u AND period = :p",
        "DELETE FROM spend_counters WHERE user_id = :u AND period = :p",
    ],
    ids=["raised", "lowered", "deleted"],
)
async def test_detects_a_spend_counter_off_the_ledger(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine, change: str
) -> None:
    """A counter that holds more or less than the spends charged to its day: a limit that lets too much
    through, or refuses too early."""
    user = seeded.users[0]
    day, _ = await _day_and_month(readonly_engine, user)
    await _tamper(migrator_engine, "spend_counters", change, {"u": user, "p": day})
    found = await _kinds(readonly_engine)
    assert set(found) == {"spend_counter_mismatch"}
    assert found["spend_counter_mismatch"].sample_ids == (f"{user}:{day}",)


async def test_detects_a_spend_charged_to_another_addis_day(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """The day's charges counted on another day (one with no charges of its own: the review's NIT 1, the seed
    may have charged the day before): that day's limit is short, the charges' day has room it shouldn't. Both
    rows are named."""
    user = seeded.users[0]
    day, _ = await _day_and_month(readonly_engine, user)
    before = "D:2000-01-01"
    await _tamper(
        migrator_engine,
        "spend_counters",
        "UPDATE spend_counters SET period = :b WHERE user_id = :u AND period = :p",
        {"u": user, "p": day, "b": before},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"spend_counter_mismatch"}
    assert found["spend_counter_mismatch"].sample_ids == tuple(sorted([f"{user}:{day}", f"{user}:{before}"]))


async def test_detects_a_cancel_refund_that_kept_its_limit_room(
    seeded: SeedSummary, app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """A cancel gives each refunded spend's room back (`refund_spend`, B07 plan D4): clean. A refund whose
    room stayed taken leaves the day and the month holding a spend that was given back."""
    user = seeded.users[0]
    day, month = await _day_and_month(readonly_engine, user)
    await _cancel(app_engine, seeded.drops["live"])
    assert await _kinds(readonly_engine) == {}
    async with readonly_engine.connect() as conn:
        fee = (
            await conn.execute(
                text("SELECT fee_santim FROM bids WHERE drop_id = :d AND user_id = :u ORDER BY seq LIMIT 1"),
                {"d": seeded.drops["live"], "u": user},
            )
        ).scalar_one()
    await _tamper(
        migrator_engine,
        "spend_counters",
        "UPDATE spend_counters SET spent_santim = spent_santim + :f "
        "WHERE user_id = :u AND period IN (:d, :m)",
        {"f": fee, "u": user, "d": day, "m": month},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"spend_counter_mismatch"}
    assert found["spend_counter_mismatch"].sample_ids == tuple(sorted([f"{user}:{day}", f"{user}:{month}"]))


async def test_a_dispute_refund_leaves_its_spend_counted(
    seeded: SeedSummary, app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """Plan D1: only `refund_spend`'s refunds (ENTRY_FEE_REFUND, DROP_CANCEL_REFUND) give limit room back.
    A DISPUTE_REFUND (booked through `wallet.credit`; no code books one yet) leaves its spend counted: clean.
    Its room given back anyway shows."""
    user = seeded.users[0]
    day, month = await _day_and_month(readonly_engine, user)
    async with tx(app_engine) as conn:
        bid = (
            await conn.execute(
                text("SELECT ledger_entry_id, fee_santim FROM bids WHERE user_id = :u ORDER BY seq LIMIT 1"),
                {"u": user},
            )
        ).one()
        await credit(
            conn,
            user,
            Santim(int(bid.fee_santim)),
            LedgerType.DISPUTE_REFUND,
            RefType.DISPUTE,
            uuid7(),
            f"dispute:{bid.ledger_entry_id}",  # its own key namespace (review FYI), not a cancel's
            reverses=bid.ledger_entry_id,
        )
    assert await _kinds(readonly_engine) == {}
    await _tamper(
        migrator_engine,
        "spend_counters",
        "UPDATE spend_counters SET spent_santim = spent_santim - :f "
        "WHERE user_id = :u AND period IN (:d, :m)",
        {"f": int(bid.fee_santim), "u": user, "d": day, "m": month},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"spend_counter_mismatch"}
    assert found["spend_counter_mismatch"].sample_ids == tuple(sorted([f"{user}:{day}", f"{user}:{month}"]))


async def test_spend_counters_agree_with_the_limits_at_addis_midnight(
    app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """The invariant's day and month (`AT TIME ZONE 'Africa/Addis_Ababa'`) are the keys `wallet.spend` charges
    (`core.limits.addis_day_key` / `addis_month_key`): entry fees charged on both sides of an Addis midnight
    that is also a month's end (UTC+3: 21:00Z), and of an ordinary one, are clean; so is a cancel of one of
    the two drops they joined, its refunds given back on the day and month charged (`refund_spend` at
    `registered_at`, the review's NIT 3). A registration moved 1 ms back over that midnight is charged to
    the other day and month: four rows disagree."""
    from datetime import UTC

    from app.core.limits import addis_day_key, addis_month_key
    from tests._bidders import register
    from tests._drops import insert_drop, insert_product

    ms = timedelta(milliseconds=1)
    month_end = datetime(2026, 11, 30, 21, 0, tzinfo=UTC)  # 1 Dec 2026 00:00 in Addis Ababa
    ordinary = datetime(2026, 11, 15, 21, 0, tzinfo=UTC)
    times = [month_end - ms, month_end, ordinary - ms, ordinary]
    assert [addis_day_key(t) for t in times] == [
        "D:2026-11-30",
        "D:2026-12-01",
        "D:2026-11-15",
        "D:2026-11-16",
    ]
    assert addis_month_key(month_end - ms) == "M:2026-11" and addis_month_key(month_end) == "M:2026-12"
    async with tx(app_engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn), entry_fee_santim=1000)
        cancelled, _ = await insert_drop(conn, await insert_product(conn), entry_fee_santim=1000)
        users = [await insert_user(conn) for _ in times]
        for user in users:
            await credit(
                conn,
                uuid.UUID(user),
                Santim(5000),
                LedgerType.TEST_CREDIT,
                RefType.TEST,
                uuid7(),
                f"t:{user}",
            )
        for user, at in zip(users, times, strict=True):
            await register(conn, drop, uuid.UUID(user), 1000, at)
            await register(conn, cancelled, uuid.UUID(user), 1000, at)
    assert await _kinds(readonly_engine) == {}
    await _cancel(app_engine, cancelled)
    assert await _kinds(readonly_engine) == {}
    await _tamper(
        migrator_engine,
        "registrations",
        "UPDATE registrations SET registered_at = registered_at - interval '1 millisecond' "
        "WHERE drop_id = :d AND user_id = :u",
        {"d": drop, "u": users[1]},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"spend_counter_mismatch"}
    periods = ["D:2026-11-30", "D:2026-12-01", "M:2026-11", "M:2026-12"]
    assert found["spend_counter_mismatch"].sample_ids == tuple(sorted(f"{users[1]}:{p}" for p in periods))


async def _command(app_engine: AsyncEngine, drop_id: uuid.UUID, command: str) -> None:
    """A two-admin pause or resume as the second admin's approval applies it (B21f's audit data), no API."""
    async with tx(app_engine, lock_timeout_ms=LIFECYCLE_LOCK_TIMEOUT_MS) as conn:
        drop = await lock(conn, drop_id)
        now = await db_now_ms(conn)
        ctx = CommandContext(uuid.uuid4(), ADMIN_A, ADMIN_B, f"a {command} for the test", "approved")
        result = await apply_command(conn, command, drop, now, ctx)
        await write_command_audit(conn, drop_id, ctx, result)


async def _deadlines(engine: AsyncEngine, drop_id: uuid.UUID) -> tuple[datetime, datetime]:
    """(`drops.deadline_at`, the last bid's `deadline_after`)."""
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT d.deadline_at, b.deadline_after FROM drops d "
                    "JOIN bids b ON b.drop_id = d.id AND b.seq = d.last_seq WHERE d.id = :d"
                ),
                {"d": drop_id},
            )
        ).one()
    return row.deadline_at, row.deadline_after


async def test_detects_an_early_close_at_a_stale_deadline(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """B12 concurrency review L6: a drop closed (and awarded) a second before its last bid's deadline, its
    `deadline_at` moved with it, passes `close_time_wrong` (`closed_at = deadline_at`, the award agrees)."""
    drop = seeded.drops["awarded"]
    await _tamper(
        migrator_engine,
        "drops",
        "UPDATE drops SET deadline_at = deadline_at - interval '1 second', "
        "closed_at = closed_at - interval '1 second' WHERE id = :d",
        {"d": drop},
    )
    await _tamper(
        migrator_engine,
        "awards",
        "UPDATE awards SET closed_at = closed_at - interval '1 second' WHERE drop_id = :d",
        {"d": drop},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"deadline_not_last_bid"}
    assert found["deadline_not_last_bid"].sample_ids == (str(drop),)


@pytest.mark.parametrize("shift", ["- interval '1 millisecond'", "+ interval '1 millisecond'"])
async def test_detects_a_live_deadline_off_the_last_bid(
    seeded: SeedSummary, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine, shift: str
) -> None:
    """A LIVE drop that would close before its last bid's deadline, or run past it."""
    drop = seeded.drops["live"]
    await _tamper(
        migrator_engine,
        "drops",
        f"UPDATE drops SET deadline_at = deadline_at {shift} WHERE id = :d",
        {"d": drop},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"deadline_not_last_bid"}
    assert found["deadline_not_last_bid"].sample_ids == (str(drop),)


async def test_a_resume_after_the_last_bid_sets_the_deadline(
    seeded: SeedSummary, app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """Plan D2 (§7 conflict 1): a pause and resume after the last bid move `deadline_at` past that bid's
    `deadline_after` (`_MARK_RESUMED`), and that is clean (B21f's `lastSeq` places the resume after the bid).
    The deadline left at the bid's, as if the resume hadn't moved it, is flagged."""
    import asyncio

    drop = seeded.drops["live"]
    await _command(app_engine, drop, "pause")
    await asyncio.sleep(0.02)  # a pause of at least a millisecond, so the resume moves the deadline
    await _command(app_engine, drop, "resume")
    deadline_at, last_bid_deadline = await _deadlines(readonly_engine, drop)
    assert deadline_at > last_bid_deadline
    assert await _kinds(readonly_engine) == {}
    await _tamper(
        migrator_engine,
        "drops",
        "UPDATE drops SET deadline_at = :dl WHERE id = :d",
        {"dl": last_bid_deadline, "d": drop},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"deadline_not_last_bid"}
    assert found["deadline_not_last_bid"].sample_ids == (str(drop),)


async def test_a_resume_after_the_last_bid_that_cant_be_read_is_flagged(
    seeded: SeedSummary, app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """Plan D2 (concurrency-clock review NIT 2): a real resume after the last bid whose audit row can't be
    read (its `resumedAt` disagrees with its pause's time + `pausedMs`, B21i) extends nothing, so the deadline
    it set is flagged, never excused. The edit breaks the audit chain too."""
    import asyncio

    drop = seeded.drops["live"]
    await _command(app_engine, drop, "pause")
    await asyncio.sleep(0.02)  # a pause of at least a millisecond, so the resume moves the deadline
    await _command(app_engine, drop, "resume")
    assert await _kinds(readonly_engine) == {}
    await _tamper(
        migrator_engine,
        "audit_log",
        "UPDATE audit_log SET data = jsonb_set(data, '{resumedAt}', to_jsonb(CAST(:r AS text))) "
        "WHERE entity = 'drop' AND entity_id = :d AND action = 'drop.resumed'",
        {"r": "2000-01-01T00:00:00.000Z", "d": drop},
    )
    found = await _kinds(readonly_engine)
    assert set(found) == {"deadline_not_last_bid", "audit_hash_chain"}
    assert found["deadline_not_last_bid"].sample_ids == (str(drop),)


async def test_a_paused_drop_and_a_drop_without_bids_are_clean(
    seeded: SeedSummary, app_engine: AsyncEngine, migrator_engine: AsyncEngine, readonly_engine: AsyncEngine
) -> None:
    """A pause leaves `deadline_at`. A LIVE drop without bids is skipped, whatever its deadline (the chaos and
    load harnesses move a quiet drop's)."""
    await _command(app_engine, seeded.drops["live"], "pause")
    assert await _kinds(readonly_engine) == {}
    from tests._drops import insert_drop, insert_product

    async with tx(app_engine) as conn:
        quiet, _ = await insert_drop(conn, await insert_product(conn), start_in=timedelta(minutes=-1))
    await _tamper(
        migrator_engine,
        "drops",
        "UPDATE drops SET status = 'LIVE', started_at = start_at, "
        "deadline_at = start_at + interval '17 hours' WHERE id = :d",
        {"d": quiet},
    )
    assert await _kinds(readonly_engine) == {}


_REFUNDS_OF = (
    "SELECT r.id FROM ledger_entries r JOIN ledger_entries o ON o.id = r.reverses_entry_id "
    "WHERE r.type = 'ENTRY_FEE_REFUND' AND o.ref_id = :d"
)


@pytest.mark.parametrize(
    ("table", "change", "flagged"),
    [
        ("drops", "UPDATE drops SET funding_checked_at = funding_checked_at - interval '30 seconds'", False),
        ("drops", "UPDATE drops SET funding_checked_at = funding_checked_at + interval '1 second'", True),
        ("drops", "UPDATE drops SET funding_checked_at = NULL", True),
        ("ledger_entries", "UPDATE ledger_entries SET created_at = created_at + interval '1 second'", True),
    ],
    ids=[
        "gate-time-earlier-is-clean",
        "refunds-before-the-gate",
        "no-gate-time",
        "refunds-after-its-audit-row",
    ],
)
async def test_detects_an_entry_refund_outside_the_old_gates_transaction(
    seeded: SeedSummary,
    app_engine: AsyncEngine,
    migrator_engine: AsyncEngine,
    readonly_engine: AsyncEngine,
    table: str,
    change: str,
    flagged: bool,
) -> None:
    """B25d ledger-money NIT 6: a POSTPONED drop's entry refund counts only if the old gate's own transaction
    booked it: at or after its decision time (`funding_checked_at`) and before its ENGINE `drop.postponed`
    audit row (B12c ledger-money review MINOR 1: no fixed window, so an earlier decision time is still clean,
    review NIT 2). `test_an_old_gate_postpone_is_clean` is the gate's own rows."""
    drop = seeded.drops["scheduled"]
    await legacy_gate_postpone(app_engine, drop)
    assert await _kinds(readonly_engine) == {}
    where = " WHERE id = :d" if table == "drops" else f" WHERE id IN ({_REFUNDS_OF})"
    await _tamper(migrator_engine, table, change + where, {"d": drop})
    async with readonly_engine.connect() as conn:
        refunds = [str(r) for (r,) in await conn.execute(text(_REFUNDS_OF), {"d": drop})]
    found = await _kinds(readonly_engine)
    assert len(refunds) == 2
    if not flagged:
        assert found == {}
        return
    assert set(found) == {"refund_without_cancel"}
    assert found["refund_without_cancel"].sample_ids == tuple(sorted(refunds))
