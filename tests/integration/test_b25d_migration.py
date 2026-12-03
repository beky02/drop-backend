"""B25d: migration 0024 (plan §1, D1–D5). At head on the test database, as the app role: a spend refund
(`ENTRY_FEE_REFUND`, `DROP_CANCEL_REFUND`) is booked only for a CANCELLED drop, naming the drop or bid its
debit paid for, and SCHEDULED never becomes POSTPONED. On the migration database: the upgrade refused while a
drop runs or starts within 30 minutes, the downgrade back to 0023 with 0005's guard restored word for word,
and up again.
"""

from __future__ import annotations

import asyncio
import importlib.util
import uuid
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.lifecycle import STATUSES
from app.core.money import Santim
from app.modules.wallet.interface import LedgerEntry, LedgerType, RefType, credit, refund_spend, spend
from app.shared.db import db_now_ms, sqlstate_of, tx
from app.shared.ids import uuid7
from tests._db import DbUrls, alembic_config, insert_user
from tests._drops import (
    STATUS_GUARD,
    as_migrator_without,
    insert_bid_row,
    insert_drop,
    insert_product,
    legacy_gate_postpone,
    phases_json,
)
from tools.seed import seed

pytestmark = pytest.mark.slow

BEFORE = "0023_admin_postpone"
REFUND = "0024_refund_needs_cancel"
FEE = 1000
REFUSED = "is booked only for a cancelled drop"
_STATUS_GUARD = "SELECT pg_get_functiondef('public.guard_drop_status()'::regprocedure)"
_SPEC = importlib.util.spec_from_file_location(
    "migration_0024", Path(__file__).parents[2] / "migrations/versions/0024_refund_needs_cancel.py"
)
assert _SPEC is not None and _SPEC.loader is not None
MIGRATION = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(MIGRATION)


@pytest.fixture(autouse=True)
def _paid_flags(paid_flags_on: DbUrls) -> None:
    """ADR-009: the debits under the refunds move ETB, so the paid flags are switched ON."""


async def _funded(conn: AsyncConnection) -> uuid.UUID:
    user = uuid.UUID(await insert_user(conn))
    await credit(conn, user, Santim(50_000), LedgerType.TEST_CREDIT, RefType.TEST, uuid7(), "fund")
    return user


async def _drop(conn: AsyncConnection, status: str) -> uuid.UUID:
    """A drop inserted in `status` (0005's guard sees updates only)."""
    drop, _ = await insert_drop(conn, await insert_product(conn), status=status)
    return drop


async def _entry_fee(engine: AsyncEngine, status: str | None) -> tuple[uuid.UUID, LedgerEntry]:
    """A paid entry fee of a drop in `status` (None: of no drop at all). Returns (user, its debit)."""
    async with tx(engine) as conn:
        user = await _funded(conn)
        drop = uuid7() if status is None else await _drop(conn, status)
        now = await db_now_ms(conn)
        paid = await spend(
            conn,
            user,
            Santim(FEE),
            LedgerType.ENTRY_FEE_DEBIT,
            RefType.REGISTRATION,
            drop,
            f"entry:{drop}",
            now,
        )
    return user, paid.entry


async def _bid_fee(
    engine: AsyncEngine, status: str | None, *, bid_row: bool = True
) -> tuple[uuid.UUID, LedgerEntry]:
    """A BALANCE bid's fee in a drop in `status`, with its `bids` row unless `bid_row=False` (None: no drop,
    no bid). Returns (user, its debit)."""
    async with tx(engine) as conn:
        user = await _funded(conn)
        bid = uuid7()
        now = await db_now_ms(conn)
        paid = await spend(conn, user, Santim(200), LedgerType.BID_DEBIT, RefType.BID, bid, f"bid:{bid}", now)
        if status is not None and bid_row:
            await insert_bid_row(
                conn, await _drop(conn, status), user, paid.entry.id, bid_id=bid, fee_santim=200
            )
    return user, paid.entry


async def _refund(
    engine: AsyncEngine, user: uuid.UUID, paid: LedgerEntry, *, ref: uuid.UUID | None = None
) -> LedgerEntry:
    """Book the refund of `paid` as the cancel does (`refund_spend`), naming `ref` (default: its debit's)."""
    type_, ref_type = (
        (LedgerType.ENTRY_FEE_REFUND, RefType.REGISTRATION)
        if paid.type == LedgerType.ENTRY_FEE_DEBIT
        else (LedgerType.DROP_CANCEL_REFUND, RefType.BID)
    )
    async with tx(engine) as conn:
        return await refund_spend(
            conn,
            user,
            Santim(-paid.amount_santim),
            type_,
            ref_type,
            paid.ref_id if ref is None else ref,
            f"refund:{paid.id}",
            reverses=paid.id,
            charged_at=paid.created_at,
        )


async def _refused(engine: AsyncEngine, user: uuid.UUID, paid: LedgerEntry, **kw: Any) -> None:
    with pytest.raises(DBAPIError) as caught:
        await _refund(engine, user, paid, **kw)
    assert sqlstate_of(caught.value) == "23514", caught.value
    assert REFUSED in str(caught.value.orig)


# ---------------------------------------------------------------- at head, as the app role
@pytest.mark.parametrize("status", STATUSES)
async def test_entry_fee_refund_needs_a_cancelled_drop(app_engine: AsyncEngine, status: str) -> None:
    """O6 (only a cancel refunds): booked for a CANCELLED drop; refused for every other status, the old
    POSTPONED and NO_WINNER included (B25a: no gate, no refund when nobody bid)."""
    user, paid = await _entry_fee(app_engine, status)
    if status == "CANCELLED":
        refund = await _refund(app_engine, user, paid)
        assert (refund.type, refund.ref_id, refund.amount_santim) == ("ENTRY_FEE_REFUND", paid.ref_id, FEE)
    else:
        await _refused(app_engine, user, paid)


@pytest.mark.parametrize("status", STATUSES)
async def test_bid_fee_refund_needs_a_cancelled_drop(app_engine: AsyncEngine, status: str) -> None:
    """D1: a `DROP_CANCEL_REFUND` too, its drop found through the bid its debit paid for."""
    user, paid = await _bid_fee(app_engine, status)
    if status == "CANCELLED":
        refund = await _refund(app_engine, user, paid)
        assert (refund.type, refund.ref_id, refund.amount_santim) == ("DROP_CANCEL_REFUND", paid.ref_id, 200)
    else:
        await _refused(app_engine, user, paid)


async def test_a_refund_with_no_drop_or_bid_is_refused(app_engine: AsyncEngine) -> None:
    """An entry fee naming no drop, a bid fee with no drop, and a bid fee whose bid row is missing."""
    for user, paid in (
        await _entry_fee(app_engine, None),
        await _bid_fee(app_engine, None),
        await _bid_fee(app_engine, "CANCELLED", bid_row=False),
    ):
        await _refused(app_engine, user, paid)


async def test_a_refund_names_its_debits_drop_or_bid(app_engine: AsyncEngine) -> None:
    """D2: the refund's own `ref_id` is its debit's, even when both drops are cancelled (the refund sums read
    the refund's `ref_id`); and the money rule follows the debit, not the refund's ref."""
    async with tx(app_engine) as conn:
        other_cancelled = await _drop(conn, "CANCELLED")
    user, paid = await _entry_fee(app_engine, "CANCELLED")
    await _refused(app_engine, user, paid, ref=other_cancelled)
    user, paid = await _entry_fee(app_engine, "LIVE")
    await _refused(app_engine, user, paid, ref=other_cancelled)  # a live drop's fee, naming a cancelled drop
    user, paid = await _bid_fee(app_engine, "CANCELLED")
    await _refused(app_engine, user, paid, ref=uuid7())
    await _refund(app_engine, user, paid)  # its own bid: booked


async def test_a_bid_fee_refund_needs_the_bid_its_debit_names(app_engine: AsyncEngine) -> None:
    """D2 for a bid fee: the bid row holding the debit must be the one the debit (and the refund) names. A
    `BID_DEBIT` naming bid X whose `bids` row is Y (in a cancelled drop) is refused even though the refund
    names X, as its debit does."""
    async with tx(app_engine) as conn:
        user = await _funded(conn)
        named, other = uuid7(), uuid7()
        now = await db_now_ms(conn)
        paid = await spend(
            conn, user, Santim(200), LedgerType.BID_DEBIT, RefType.BID, named, f"bid:{named}", now
        )
        await insert_bid_row(
            conn, await _drop(conn, "CANCELLED"), user, paid.entry.id, bid_id=other, fee_santim=200
        )
    await _refused(app_engine, user, paid.entry)


async def test_scheduled_never_becomes_postponed(app_engine: AsyncEngine) -> None:
    """D3: nothing produces POSTPONED since B25a; the guard refuses the move (a drop made POSTPONED would
    strand its entries: POSTPONED → CANCELLED is refused, and so is a refund for it). SCHEDULED → CANCELLED
    and LIVE stay."""
    async with tx(app_engine) as conn:
        drops = [await _drop(conn, "SCHEDULED") for _ in range(3)]
    with pytest.raises(DBAPIError) as caught:
        async with tx(app_engine) as conn:
            await conn.execute(text("UPDATE drops SET status = 'POSTPONED' WHERE id = :d"), {"d": drops[0]})
    assert sqlstate_of(caught.value) == "23514", caught.value
    assert "SCHEDULED -> POSTPONED is not a lifecycle transition" in str(caught.value.orig)
    async with tx(app_engine) as conn:
        for drop, status in zip(drops[1:], ("CANCELLED", "LIVE"), strict=True):
            await conn.execute(text("UPDATE drops SET status = :s WHERE id = :d"), {"s": status, "d": drop})


async def test_0024_functions_are_hardened(migrator_engine: AsyncEngine) -> None:
    """As every guard since 0001: owned by `drop_migrator`, a fixed `search_path`, not SECURITY DEFINER, no
    EXECUTE for the app roles; the refund trigger fires on the two refund types only (the bid's and the join's
    debits pay the `WHEN` test alone)."""
    async with migrator_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT p.proname, p.proconfig, p.prosecdef, pg_get_userbyid(p.proowner), "
                    "has_function_privilege('drop_app', p.oid, 'EXECUTE'), "
                    "has_function_privilege('drop_readonly', p.oid, 'EXECUTE') "
                    "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'public' "
                    "AND p.proname IN ('guard_drop_status', 'require_cancelled_drop_refund') "
                    "ORDER BY p.proname"
                )
            )
        ).all()
        (definition,) = (
            await conn.execute(
                text(
                    "SELECT pg_get_triggerdef(oid) FROM pg_trigger "
                    "WHERE tgrelid = 'ledger_entries'::regclass "
                    "AND tgname = 'ledger_entries_refund_needs_cancel'"
                )
            )
        ).one()
    hardened = (["search_path=pg_catalog, pg_temp"], False, "drop_migrator", False, False)
    assert [tuple(r) for r in rows] == [
        ("guard_drop_status", *hardened),
        ("require_cancelled_drop_refund", *hardened),
    ]
    assert "BEFORE INSERT ON public.ledger_entries FOR EACH ROW" in definition
    assert "(new.type = ANY (ARRAY['ENTRY_FEE_REFUND'::text, 'DROP_CANCEL_REFUND'::text]))" in definition


async def test_the_trigger_fires_after_the_older_guards(migrator_engine: AsyncEngine) -> None:
    """PostgreSQL fires the BEFORE INSERT row triggers of a table in name order: the mirrored-reversal and the
    paid-flag refusals come first, with their messages, as before 0024."""
    async with migrator_engine.connect() as conn:
        names = [
            str(n)
            for (n,) in (
                await conn.execute(
                    text(
                        "SELECT tgname FROM pg_trigger WHERE tgrelid = 'ledger_entries'::regclass "
                        "AND NOT tgisinternal AND tgtype & 2 = 2 AND tgtype & 4 = 4 ORDER BY tgname"
                    )
                )
            ).all()
        ]
    ours = names.index("ledger_entries_refund_needs_cancel")
    assert names.index("ledger_entries_mirrored_reversal") < ours
    assert names.index("ledger_entries_paid_flag") < ours


async def test_the_pre_deploy_check(app_engine: AsyncEngine) -> None:
    """render-staging.md's check before 0024 (`PRE_DEPLOY_CHECK`, concurrency review NIT 6, money review MINOR
    2): all three counts 0 on data the app made (the seed's drops, bids and paid entries) and an old gate
    postpone; a POSTPONED drop that kept an ACTIVE registration is counted."""
    summary = await seed(app_engine, env="test")
    await legacy_gate_postpone(app_engine, summary.drops["scheduled"])

    async def counts() -> tuple[int, ...]:
        async with app_engine.connect() as conn:
            return tuple((await conn.execute(text(MIGRATION.PRE_DEPLOY_CHECK))).one())

    assert await counts() == (0, 0, 0)
    async with tx(app_engine) as conn:
        product = await insert_product(conn)
        stranded, _ = await insert_drop(conn, product, entry_fee_santim=0)
        await conn.execute(
            text("INSERT INTO registrations (drop_id, user_id) VALUES (:d, :u)"),
            {"d": stranded, "u": uuid.UUID(await insert_user(conn))},
        )
    async with as_migrator_without(app_engine, STATUS_GUARD) as conn:  # a gate that forgot its refunds
        await conn.execute(text("UPDATE drops SET status = 'POSTPONED' WHERE id = :d"), {"d": stranded})
    assert await counts() == (1, 0, 0)


# ---------------------------------------------------------------- on the migration database
async def _as_admin(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            # rows stand alone (no product): FKs and triggers are off under `replica`
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params or {})
            return [tuple(r) for r in result.all()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _admin(urls: DbUrls, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    return asyncio.run(_as_admin(urls.mig_db_admin, sql, params))


def _seed_drop(urls: DbUrls, status: str, minutes: int) -> uuid.UUID:
    """A drop starting `minutes` from the database's clock (no clock read here)."""
    drop = uuid7()
    _admin(
        urls,
        "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, "
        "phases, max_duration_s, min_registrations, entry_fee_santim, code) "
        "SELECT :id, :p, :s, s - interval '1 day', s, :ladder, CAST(:phases AS jsonb), 10800, 2, 1000, "
        "drop_code() "
        "FROM (SELECT date_trunc('milliseconds', clock_timestamp()) + :mins * interval '1 minute' AS s) t",
        {
            "id": drop,
            "p": uuid.uuid4(),
            "s": status,
            "mins": minutes,
            "ladder": list(DEFAULT_LADDER_SANTIM),
            "phases": phases_json(),
        },
    )
    return drop


def _upgrade_refused(cfg: Any) -> None:
    with pytest.raises(DBAPIError) as caught:  # never while a drop runs or is about to start
        command.upgrade(cfg, REFUND)
    assert getattr(caught.value.orig, "sqlstate", None) == "55006", caught.value


def _ours(urls: DbUrls) -> list[Any]:
    return _admin(
        urls,
        "SELECT (SELECT count(*) FROM pg_trigger WHERE tgname = 'ledger_entries_refund_needs_cancel'), "
        "(SELECT count(*) FROM pg_proc WHERE proname = 'require_cancelled_drop_refund')",
    )


def test_upgrade_refused_mid_drop_and_downgrade_restores_0023(db_urls: DbUrls) -> None:
    cfg = alembic_config(db_urls.mig_db_migrator)
    command.upgrade(cfg, BEFORE)
    try:
        guard_0005 = _admin(db_urls, _STATUS_GUARD)
        assert "'LIVE','POSTPONED','CANCELLED'" in guard_0005[0][0]
        live = _seed_drop(db_urls, "LIVE", -1)
        _upgrade_refused(cfg)
        _admin(db_urls, "UPDATE drops SET status = 'CANCELLED' WHERE id = :d", {"d": live})
        soon = _seed_drop(db_urls, "SCHEDULED", 25)  # the old gate's T−30 window (D5)
        _upgrade_refused(cfg)
        _admin(db_urls, "UPDATE drops SET start_at = start_at + interval '1 hour' WHERE id = :d", {"d": soon})
        assert _ours(db_urls) == [(0, 0)]

        command.upgrade(cfg, REFUND)
        assert _ours(db_urls) == [(1, 1)]
        guard = _admin(db_urls, _STATUS_GUARD)[0][0]
        assert "(OLD.status = 'SCHEDULED' AND NEW.status IN ('LIVE','CANCELLED'))" in guard

        live = _seed_drop(db_urls, "LIVE", -1)
        with pytest.raises(DBAPIError) as caught:  # never undone while a drop runs (concurrency NIT 3)
            command.downgrade(cfg, BEFORE)
        assert getattr(caught.value.orig, "sqlstate", None) == "55006", caught.value
        assert _ours(db_urls) == [(1, 1)]
        _admin(db_urls, "UPDATE drops SET status = 'CANCELLED' WHERE id = :d", {"d": live})
        _admin(db_urls, "UPDATE drops SET start_at = start_at - interval '1 hour' WHERE id = :d", {"d": soon})

        command.downgrade(cfg, BEFORE)  # a drop about to start doesn't hold a rollback back
        assert _admin(db_urls, _STATUS_GUARD) == guard_0005  # 0005's guard back, word for word
        assert _ours(db_urls) == [(0, 0)]

        _admin(db_urls, "UPDATE drops SET start_at = start_at + interval '1 hour' WHERE id = :d", {"d": soon})
        command.upgrade(cfg, REFUND)  # and up again, the drop away again
        assert _ours(db_urls) == [(1, 1)]
    finally:
        _admin(db_urls, "DELETE FROM drops")
        command.downgrade(cfg, "base")
