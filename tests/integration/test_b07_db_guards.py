"""Migration 0005 guards (B07), exercised as the app role (`drop_app`).

- Criterion 6 (ADR-009 amendment): an `ADMIN_ADJUSTMENT` needs an APPROVED adjustment approval by two
  different admins for the same user and signed amount, and each approval backs at most one entry.
- `admin_approvals`: inserted PENDING, stamped with the DB clock, open for at most 24 h; PENDING → APPROVED
  (another admin, before `expires_at`, stamped with the DB clock), → EXPIRED (after it) or → SUPERSEDED
  (another request for the command was approved); nothing else changes; no DELETE; the kind decides the
  columns; adjustments at most ETB 1,000, booked before the approval expires; one PENDING request per drop,
  command and requester.
- `drops.cancel_reason` is final once set.
- `drops_status_guard`: only the lifecycle transitions (`core.lifecycle.ALLOWED_TRANSITIONS`).
- `free_tokens.restores_bid_id`: a restored token replaces its owner's FREE_TOKEN bid in a CANCELLED drop,
  once (B18a: the app restores none any more; the guard still stands, tested over history rows).
"""

from __future__ import annotations

import asyncio
import itertools
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.core.lifecycle import ALLOWED_TRANSITIONS, STATUSES
from app.core.money import Santim
from app.modules.approvals.interface import approve_adjustment, request_adjustment
from app.modules.wallet.interface import LedgerType, RefType, credit, debit, get_balance
from app.shared.db import db_now_ms, sqlstate_of, tx
from app.shared.errors import ProblemError
from app.shared.ids import uuid7
from tests._db import ADMIN_A, ADMIN_B, DbUrls, insert_user
from tests._drops import insert_drop, insert_product

pytestmark = pytest.mark.slow

TTL = timedelta(minutes=15)
CHECK_VIOLATION = "23514"
UNIQUE_VIOLATION = "23505"


async def _funded_user(conn: AsyncConnection, balance: int = 50_000) -> uuid.UUID:
    user = uuid.UUID(await insert_user(conn))
    ref = uuid.uuid4()
    await credit(conn, user, Santim(balance), LedgerType.TEST_CREDIT, RefType.TEST, ref, f"fund:{ref}")
    return user


async def _approved(conn: AsyncConnection, user: uuid.UUID, amount: int) -> uuid.UUID:
    """Admin A requests, admin B approves, through `modules/approvals` (what an adjustment API will call)."""
    now = await db_now_ms(conn)
    asked = await request_adjustment(
        conn, user, amount, reason="ledger correction", requested_by=ADMIN_A, now=now, ttl=TTL
    )
    done = await approve_adjustment(conn, asked.id, approver=ADMIN_B, note="checked the case", now=now)
    assert done.status == "APPROVED"
    return asked.id


async def _raw_adjustment(conn: AsyncConnection, user: uuid.UUID, amount: int, ref: uuid.UUID) -> None:
    """An ADMIN_ADJUSTMENT row written straight into the ledger by the app role (no wallet service)."""
    wallet = (
        await conn.execute(
            text("SELECT balance_santim, version FROM wallets WHERE user_id = :u"), {"u": user}
        )
    ).one()
    await conn.execute(
        text(
            "INSERT INTO ledger_entries (id, user_id, type, amount_santim, balance_before_santim, "
            "balance_after_santim, ref_type, ref_id, idempotency_key, wallet_version) "
            "VALUES (:id, :u, 'ADMIN_ADJUSTMENT', :a, :b, :af, 'ADMIN', :ref, :k, :v)"
        ),
        {
            "id": uuid7(),
            "u": user,
            "a": amount,
            "b": wallet.balance_santim,
            "af": wallet.balance_santim + amount,
            "ref": ref,
            "k": f"adj:{uuid.uuid4()}",
            "v": wallet.version + 1,
        },
    )


async def _refused(engine: AsyncEngine, action: Any, state: str = CHECK_VIOLATION) -> DBAPIError:
    with pytest.raises(DBAPIError) as info:
        async with tx(engine) as conn:
            await action(conn)
    assert sqlstate_of(info.value) == state, info.value
    return info.value


async def _forge_approval(admin_url: str, **cols: Any) -> uuid.UUID:
    """An approval row written with every trigger off (superuser, replica mode): what a broken or compromised
    writer could leave behind. CHECK constraints still apply."""
    approval_id = uuid.uuid4()
    values = {
        "id": approval_id,
        "kind": "ADMIN_ADJUSTMENT",
        "user_id": None,
        "amount": 500,
        "by": ADMIN_A,
        "status": "APPROVED",
        "approver": ADMIN_A,
    } | cols
    engine = create_async_engine(admin_url)
    async with engine.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "INSERT INTO admin_approvals (id, kind, user_id, amount_santim, reason, requested_by, "
                "requested_at, expires_at, status, approved_by, approved_at, approval_note) VALUES "
                "(:id, :kind, :user_id, :amount, 'forged approval', :by, date_trunc('milliseconds', now()), "
                "date_trunc('milliseconds', now()) + interval '1 hour', :status, :approver, "
                "date_trunc('milliseconds', now()), 'forged note')"
            ),
            values,
        )
    await engine.dispose()
    return approval_id


# ------------------------------------------------------------------ criterion 6
async def test_admin_adjustment_without_approval_refused(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        user = await _funded_user(conn)
    err = await _refused(app_engine, lambda c: _raw_adjustment(c, user, 500, uuid.uuid4()))
    assert "needs an approval by two different admins" in str(err)
    await _refused(
        app_engine,
        lambda c: credit(c, user, Santim(500), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, uuid7(), "a"),
    )
    await _refused(
        app_engine,
        lambda c: debit(c, user, Santim(500), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, uuid7(), "b"),
    )


async def test_admin_adjustment_with_a_pending_approval_refused(app_engine: AsyncEngine) -> None:
    """One approver (the request alone) is not enough."""
    async with tx(app_engine) as conn:
        user = await _funded_user(conn)
        asked = await request_adjustment(
            conn,
            user,
            500,
            reason="ledger correction",
            requested_by=ADMIN_A,
            now=await db_now_ms(conn),
            ttl=TTL,
        )
    await _refused(app_engine, lambda c: _raw_adjustment(c, user, 500, asked.id))


async def test_admin_adjustment_same_admin_twice_refused(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    async with tx(app_engine) as conn:
        user = await _funded_user(conn)
        asked = await request_adjustment(
            conn,
            user,
            500,
            reason="ledger correction",
            requested_by=ADMIN_A,
            now=await db_now_ms(conn),
            ttl=TTL,
        )
    # the service refuses an admin approving their own request …
    with pytest.raises(ProblemError) as info:
        async with tx(app_engine) as conn:
            await approve_adjustment(
                conn, asked.id, approver=ADMIN_A, note="self approval", now=await db_now_ms(conn)
            )
    assert info.value.code == "NEEDS_APPROVAL"
    # … the table guard refuses it if written directly …
    err = await _refused(
        app_engine,
        lambda c: c.execute(
            text(
                "UPDATE admin_approvals SET status = 'APPROVED', approved_by = requested_by, "
                "approved_at = date_trunc('milliseconds', clock_timestamp()), approval_note = 'self' WHERE "
                "id = :id"
            ),
            {"id": asked.id},
        ),
    )
    assert "second admin" in str(err)
    # … and a forged row (both triggers on the approvals table off) still can't back an entry
    forged = await _forge_approval(clean_db.admin, user_id=user)
    await _refused(app_engine, lambda c: _raw_adjustment(c, user, 500, forged))


@pytest.mark.parametrize(("approved", "booked"), [(500, 400), (500, -500), (-500, 500)])
async def test_admin_adjustment_other_amount_refused(
    app_engine: AsyncEngine, approved: int, booked: int
) -> None:
    async with tx(app_engine) as conn:
        user = await _funded_user(conn)
        approval = await _approved(conn, user, approved)
    await _refused(app_engine, lambda c: _raw_adjustment(c, user, booked, approval))


async def test_admin_adjustment_other_user_refused(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        user, other = await _funded_user(conn), await _funded_user(conn)
        approval = await _approved(conn, user, 500)
    await _refused(app_engine, lambda c: _raw_adjustment(c, other, 500, approval))
    await _refused(
        app_engine,
        lambda c: credit(c, other, Santim(500), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, approval, "x"),
    )


async def test_admin_adjustment_with_a_drop_approval_refused(app_engine: AsyncEngine) -> None:
    """An approved pause request is no licence to book money (a DROP_* row has no user or amount)."""
    async with tx(app_engine) as conn:
        user = await _funded_user(conn)
        drop, _ = await insert_drop(conn, await insert_product(conn))
    async with tx(app_engine) as conn:
        now = await db_now_ms(conn)
        await conn.execute(
            text(
                "INSERT INTO admin_approvals (id, kind, drop_id, reason, requested_by, requested_at, "
                "expires_at) "
                "VALUES (:id, 'DROP_PAUSE', :d, 'pause request', :a, :now, :exp)"
            ),
            {"id": (pause := uuid.uuid4()), "d": drop, "a": ADMIN_A, "now": now, "exp": now + TTL},
        )
        await conn.execute(
            text(
                "UPDATE admin_approvals SET status = 'APPROVED', approved_by = :b, approved_at = :now, "
                "approval_note = 'approved pause' WHERE id = :id"
            ),
            {"id": pause, "b": ADMIN_B, "now": now},
        )
    await _refused(app_engine, lambda c: _raw_adjustment(c, user, 500, pause))


async def test_second_entry_for_one_approval_refused(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        user = await _funded_user(conn)
        approval = await _approved(conn, user, 500)
        await credit(conn, user, Santim(500), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, approval, "adj:1")
    await _refused(app_engine, lambda c: _raw_adjustment(c, user, 500, approval), UNIQUE_VIOLATION)
    await _refused(
        app_engine,
        lambda c: credit(c, user, Santim(500), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, approval, "adj:2"),
        UNIQUE_VIOLATION,
    )


@pytest.mark.parametrize("direction", ["credit", "debit"])
async def test_admin_adjustment_approved_goes_through(app_engine: AsyncEngine, direction: str) -> None:
    """With every flag OFF (the test default): ADR-009 never gates an adjustment."""
    async with tx(app_engine) as conn:
        user = await _funded_user(conn, 10_000)
        amount = 500 if direction == "credit" else -500
        approval = await _approved(conn, user, amount)
        book = credit if direction == "credit" else debit
        entry = await book(
            conn, user, Santim(500), LedgerType.ADMIN_ADJUSTMENT, RefType.ADMIN, approval, "adj"
        )
        assert (entry.amount_santim, entry.ref_id) == (amount, approval)
        assert await get_balance(conn, user) == 10_000 + amount


# ------------------------------------------------------------------ admin_approvals write guard
async def _request_row(conn: AsyncConnection) -> uuid.UUID:
    user = uuid.UUID(await insert_user(conn))
    asked = await request_adjustment(
        conn, user, 500, reason="ledger correction", requested_by=ADMIN_A, now=await db_now_ms(conn), ttl=TTL
    )
    return asked.id


async def test_approval_must_start_pending(app_engine: AsyncEngine) -> None:
    async def insert_approved(conn: AsyncConnection) -> None:
        user = uuid.UUID(await insert_user(conn))
        await conn.execute(
            text(
                "INSERT INTO admin_approvals (id, kind, user_id, amount_santim, reason, requested_by, "
                "requested_at, "
                "expires_at, status, approved_by, approved_at, approval_note) VALUES (:id, "
                "'ADMIN_ADJUSTMENT', :u, "
                "500, 'pre-approved', :a, date_trunc('milliseconds', clock_timestamp()), "
                "date_trunc('milliseconds', clock_timestamp()) + interval '1 hour', 'APPROVED', :b, "
                "date_trunc('milliseconds', clock_timestamp()), 'note')"
            ),
            {"id": uuid.uuid4(), "u": user, "a": ADMIN_A, "b": ADMIN_B},
        )

    err = await _refused(app_engine, insert_approved)
    assert "starts PENDING" in str(err)


@pytest.mark.parametrize(
    "change",
    [
        "reason = 'rewritten reason'",
        "amount_santim = 900",
        "requested_by = gen_random_uuid()",
        "expires_at = expires_at + interval '1 day'",
        "status = 'PENDING'",
    ],
)
async def test_approved_row_is_final(app_engine: AsyncEngine, change: str) -> None:
    async with tx(app_engine) as conn:
        user = uuid.UUID(await insert_user(conn))
        approval = await _approved(conn, user, 500)
    await _refused(
        app_engine,
        lambda c: c.execute(text(f"UPDATE admin_approvals SET {change} WHERE id = :id"), {"id": approval}),
    )


async def test_pending_row_changes_only_by_approval_or_expiry(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        approval = await _request_row(conn)
    for change in (
        "reason = 'rewritten reason'",
        "amount_santim = 900",
        "status = 'EXPIRED'",
    ):  # not expired yet
        await _refused(
            app_engine,
            lambda c, change=change: c.execute(
                text(f"UPDATE admin_approvals SET {change} WHERE id = :id"), {"id": approval}
            ),
        )


async def test_expired_request_cannot_be_approved(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    async with tx(app_engine) as conn:
        approval = await _request_row(conn)
    migrator = create_async_engine(clean_db.migrator)
    async with migrator.begin() as conn:
        await conn.execute(text("ALTER TABLE admin_approvals DISABLE TRIGGER admin_approvals_write_guard"))
        await conn.execute(
            text(
                "UPDATE admin_approvals SET requested_at = requested_at - interval '2 hours', "
                "expires_at = requested_at - interval '1 hour' WHERE id = :id"
            ),
            {"id": approval},
        )
        await conn.execute(text("ALTER TABLE admin_approvals ENABLE TRIGGER admin_approvals_write_guard"))
    await migrator.dispose()
    err = await _refused(
        app_engine,
        lambda c: c.execute(
            text(
                "UPDATE admin_approvals SET status = 'APPROVED', approved_by = :b, "
                "approved_at = date_trunc('milliseconds', clock_timestamp()), approval_note = 'late' WHERE "
                "id = :id"
            ),
            {"id": approval, "b": ADMIN_B},
        ),
    )
    assert "before the request expires" in str(err)
    async with tx(app_engine) as conn:  # now it may expire
        await conn.execute(
            text("UPDATE admin_approvals SET status = 'EXPIRED' WHERE id = :id"), {"id": approval}
        )


async def test_approvals_cannot_be_deleted(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        approval = await _request_row(conn)
    err = await _refused(
        app_engine,
        lambda c: c.execute(text("DELETE FROM admin_approvals WHERE id = :id"), {"id": approval}),
        "42501",  # insufficient_privilege: no DELETE grant for drop_app
    )
    assert "permission denied" in str(err)


@pytest.mark.parametrize("amount", [0, 100_001, -100_001])
async def test_adjustment_amount_bounds(app_engine: AsyncEngine, amount: int) -> None:
    async def insert(conn: AsyncConnection) -> None:
        user = uuid.UUID(await insert_user(conn))
        await conn.execute(
            text(
                "INSERT INTO admin_approvals (id, kind, user_id, amount_santim, reason, requested_by, "
                "requested_at, "
                "expires_at) VALUES (:id, 'ADMIN_ADJUSTMENT', :u, :a, 'out of range', :by, "
                "date_trunc('milliseconds', clock_timestamp()), "
                "date_trunc('milliseconds', clock_timestamp()) + interval '1 hour')"
            ),
            {"id": uuid.uuid4(), "u": user, "a": amount, "by": ADMIN_A},
        )

    await _refused(app_engine, insert)


async def test_kind_decides_the_columns(app_engine: AsyncEngine) -> None:
    async def drop_kind_with_user(conn: AsyncConnection) -> None:
        user = uuid.UUID(await insert_user(conn))
        drop, _ = await insert_drop(conn, await insert_product(conn))
        await conn.execute(
            text(
                "INSERT INTO admin_approvals (id, kind, drop_id, user_id, reason, requested_by, "
                "requested_at, "
                "expires_at) VALUES (:id, 'DROP_CANCEL', :d, :u, 'mixed columns', :by, "
                "date_trunc('milliseconds', clock_timestamp()), "
                "date_trunc('milliseconds', clock_timestamp()) + interval '1 hour')"
            ),
            {"id": uuid.uuid4(), "d": drop, "u": user, "by": ADMIN_A},
        )

    await _refused(app_engine, drop_kind_with_user)


# ------------------------------------------------------------------ drops_status_guard
async def test_drop_status_transitions(app_engine: AsyncEngine) -> None:
    """Every (old, new) pair: allowed exactly when `core.lifecycle` allows it (the two lists are pinned)."""
    async with tx(app_engine) as conn:
        product = await insert_product(conn)
    refused: set[tuple[str, str]] = set()
    for old, new in itertools.product(STATUSES, STATUSES):
        if old == new:
            continue
        async with tx(app_engine) as conn:
            drop, _ = await insert_drop(conn, product, status=old)
        try:
            async with tx(app_engine) as conn:
                await conn.execute(text("UPDATE drops SET status = :s WHERE id = :d"), {"s": new, "d": drop})
        except DBAPIError as exc:
            assert sqlstate_of(exc) == CHECK_VIOLATION, exc
            refused.add((old, new))
    allowed = {(o, n) for o in STATUSES for n in STATUSES if o != n} - refused
    assert allowed == {(o, n) for o, targets in ALLOWED_TRANSITIONS.items() for n in targets}


async def test_cancel_reason_only_on_a_cancelled_drop(app_engine: AsyncEngine) -> None:
    async def reason_on_live(conn: AsyncConnection) -> None:
        drop, _ = await insert_drop(conn, await insert_product(conn), status="LIVE")
        await conn.execute(
            text("UPDATE drops SET cancel_reason = 'not cancelled' WHERE id = :d"), {"d": drop}
        )

    await _refused(app_engine, reason_on_live)


# ------------------------------------------------------------------ restored tokens
# B18a: the app no longer restores tokens and no FREE_TOKEN bid can be inserted (0004's trigger, the flag
# locked OFF by 0013), but the 0005 guard still stands over `free_tokens`: these tests write a token bid as
# history (superuser, replica mode) and the restore as raw SQL, as the app role.
RESTORE = text(
    "INSERT INTO free_tokens (id, user_id, granted_at, expires_at, restores_bid_id) "
    "VALUES (:id, :u, :now, :exp, :bid) ON CONFLICT (restores_bid_id) DO NOTHING RETURNING id"
)


async def _restore(conn: AsyncConnection, user: uuid.UUID, bid: uuid.UUID, now: Any) -> Any:
    params = {"id": uuid7(), "u": user, "now": now, "exp": now + timedelta(days=30), "bid": bid}
    return (await conn.execute(RESTORE, params)).first()


async def _token_bid(
    app_engine: AsyncEngine, admin_url: str, *, paid_with: str = "FREE_TOKEN", status: str = "CANCELLED"
) -> Any:
    """A FREE_TOKEN (or BALANCE) bid of history in a drop with `status`, for the guard (no hashes checked)."""
    async with tx(app_engine) as conn:
        user = uuid.UUID(await insert_user(conn))
        drop, _ = await insert_drop(conn, await insert_product(conn), status="LIVE", entry_fee_santim=0)
        now = await db_now_ms(conn)
        await conn.execute(
            text("INSERT INTO registrations (drop_id, user_id, registered_at) VALUES (:d, :u, :at)"),
            {"d": drop, "u": user, "at": now},
        )
        token = uuid7()
        await conn.execute(
            text(
                "INSERT INTO free_tokens (id, user_id, granted_at, expires_at) VALUES (:id, :u, :now, :exp)"
            ),
            {"id": token, "u": user, "now": now, "exp": now + timedelta(days=30)},
        )
        ledger = None
        if paid_with == "BALANCE":  # any ledger row satisfies the bids CHECK; enough for the token guard
            ref = uuid.uuid4()
            entry = await credit(
                conn, user, Santim(5000), LedgerType.TEST_CREDIT, RefType.TEST, ref, f"f:{ref}"
            )
            ledger = entry.id
    bid = uuid7()
    engine = create_async_engine(admin_url)
    try:
        async with engine.begin() as conn:  # past 0004's flag trigger: a bid from before B18a
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            await conn.execute(
                text(
                    "INSERT INTO bids (id, drop_id, seq, user_id, handle, bid_number, fee_santim, paid_with, "
                    "ledger_entry_id, free_token_id, accepted_at, deadline_after, prev_hash, hash) VALUES "
                    "(:id, :d, 1, :u, 'Guard_1', 1, 200, :pw, :le, :ft, :now, :deadline, :h, :h)"
                ),
                {
                    "id": bid,
                    "d": drop,
                    "u": user,
                    "pw": paid_with,
                    "le": ledger,
                    "ft": token if paid_with == "FREE_TOKEN" else None,
                    "now": now,
                    "deadline": now + timedelta(minutes=5),
                    "h": b"\x00" * 32,
                },
            )
    finally:
        await engine.dispose()
    async with tx(app_engine) as conn:
        await conn.execute(text("UPDATE drops SET status = :s WHERE id = :d"), {"s": status, "d": drop})
    return user, bid, now


async def test_restore_for_a_cancelled_token_bid_once(app_engine: AsyncEngine, clean_db: DbUrls) -> None:
    user, bid, now = await _token_bid(app_engine, clean_db.admin)
    async with tx(app_engine) as conn:
        first = await _restore(conn, user, bid, now)
        second = await _restore(conn, user, bid, now)
    assert first is not None and second is None  # at most one per bid


@pytest.mark.parametrize("case", ["balance_bid", "other_user", "drop_not_cancelled"])
async def test_restore_refused_for_the_wrong_bid(
    app_engine: AsyncEngine, clean_db: DbUrls, case: str
) -> None:
    if case == "balance_bid":
        user, bid, now = await _token_bid(app_engine, clean_db.admin, paid_with="BALANCE")
    elif case == "drop_not_cancelled":
        user, bid, now = await _token_bid(app_engine, clean_db.admin, status="AWARDED")
    else:
        _, bid, now = await _token_bid(app_engine, clean_db.admin)
        async with tx(app_engine) as conn:
            user = uuid.UUID(await insert_user(conn))

    async def restore(conn: AsyncConnection) -> None:
        await _restore(conn, user, bid, now)

    err = await _refused(app_engine, restore)
    assert "restored token" in str(err)


# ------------------------------------------------------------------ review hardening (0005)
NOW_MS = "date_trunc('milliseconds', clock_timestamp())"
ADMIN_C = uuid.UUID("00000000-0000-4000-8000-0000000000ac")


async def _insert_adjustment_request(
    conn: AsyncConnection, user: uuid.UUID, *, requested_at: str = NOW_MS, expires_at: str
) -> uuid.UUID:
    approval_id = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO admin_approvals (id, kind, user_id, amount_santim, reason, requested_by, "
            "requested_at, "
            f"expires_at) VALUES (:id, 'ADMIN_ADJUSTMENT', :u, 500, 'ledger correction', :a, {requested_at}, "
            f"{expires_at})"
        ),
        {"id": approval_id, "u": user, "a": ADMIN_A},
    )
    return approval_id


@pytest.mark.parametrize(
    ("requested_at", "expires_at", "message"),
    [
        (
            f"{NOW_MS} - interval '2 minutes'",
            f"{NOW_MS} + interval '10 minutes'",
            "stamped with the DB clock",
        ),
        (f"{NOW_MS} + interval '1 minute'", f"{NOW_MS} + interval '10 minutes'", "stamped with the DB clock"),
        (NOW_MS, f"{NOW_MS} + interval '25 hours'", "check constraint"),
    ],
    ids=["backdated", "future", "longer_than_24h"],
)
async def test_request_is_stamped_now_and_open_at_most_24h(
    app_engine: AsyncEngine, requested_at: str, expires_at: str, message: str
) -> None:
    async def insert(conn: AsyncConnection) -> None:
        user = uuid.UUID(await insert_user(conn))
        await _insert_adjustment_request(conn, user, requested_at=requested_at, expires_at=expires_at)

    assert message in str(await _refused(app_engine, insert))


@pytest.mark.parametrize(
    "approved_at",
    [f"{NOW_MS} - interval '2 minutes'", f"{NOW_MS} + interval '1 minute'"],
    ids=["past", "future"],
)
async def test_approval_is_stamped_now(app_engine: AsyncEngine, approved_at: str) -> None:
    async with tx(app_engine) as conn:
        approval = await _request_row(conn)
    err = await _refused(
        app_engine,
        lambda c: c.execute(
            text(
                f"UPDATE admin_approvals SET status = 'APPROVED', approved_by = :b, approved_at = "
                f"{approved_at}, "
                "approval_note = 'checked the case' WHERE id = :id"
            ),
            {"id": approval, "b": ADMIN_B},
        ),
    )
    assert "stamped with the DB clock" in str(err)


async def _pause_request(conn: AsyncConnection, drop: uuid.UUID, by: uuid.UUID) -> uuid.UUID:
    approval_id = uuid.uuid4()
    await conn.execute(
        text(
            "INSERT INTO admin_approvals (id, kind, drop_id, reason, requested_by, requested_at, expires_at) "
            f"VALUES (:id, 'DROP_PAUSE', :d, 'pause request', :by, {NOW_MS}, {NOW_MS} + interval '15 "
            f"minutes')"
        ),
        {"id": approval_id, "d": drop, "by": by},
    )
    return approval_id


async def test_one_pending_request_per_admin_and_set_aside_only_after_another_was_approved(
    app_engine: AsyncEngine,
) -> None:
    """Security review: one admin can't hold a command's slot for everyone; a request is set aside
    (SUPERSEDED) only once another request for that command on the drop was approved, and then it is final."""
    async with tx(app_engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn), status="LIVE")
        mine, theirs = await _pause_request(conn, drop, ADMIN_A), await _pause_request(conn, drop, ADMIN_C)
    await _refused(app_engine, lambda c: _pause_request(c, drop, ADMIN_A), UNIQUE_VIOLATION)

    def set_aside(c: AsyncConnection) -> Any:
        return c.execute(
            text("UPDATE admin_approvals SET status = 'SUPERSEDED' WHERE id = :id"), {"id": mine}
        )

    assert "set aside only" in str(await _refused(app_engine, set_aside))
    async with tx(app_engine) as conn:
        await conn.execute(
            text(
                f"UPDATE admin_approvals SET status = 'APPROVED', approved_by = :b, approved_at = {NOW_MS}, "
                "approval_note = 'approved pause' WHERE id = :id"
            ),
            {"id": theirs, "b": ADMIN_B},
        )
        await set_aside(conn)
    await _refused(
        app_engine,
        lambda c: c.execute(
            text("UPDATE admin_approvals SET status = 'PENDING' WHERE id = :id"), {"id": mine}
        ),
    )


async def test_adjustment_booked_after_its_approval_expired_refused(app_engine: AsyncEngine) -> None:
    """Money review: an approval is good until its `expires_at`, for booking too (not just for approving)."""
    async with tx(app_engine) as conn:
        user = await _funded_user(conn)
        approval = await _insert_adjustment_request(conn, user, expires_at=f"{NOW_MS} + interval '1 second'")
        await conn.execute(
            text(
                f"UPDATE admin_approvals SET status = 'APPROVED', approved_by = :b, approved_at = {NOW_MS}, "
                "approval_note = 'checked the case' WHERE id = :id"
            ),
            {"id": approval, "b": ADMIN_B},
        )
    for _ in range(50):  # until the DB clock passes expires_at (about 1 s)
        async with app_engine.connect() as conn:
            if (
                await conn.execute(
                    text("SELECT clock_timestamp() >= expires_at FROM admin_approvals WHERE id = :id"),
                    {"id": approval},
                )
            ).scalar_one():
                break
        await asyncio.sleep(0.05)
    err = await _refused(app_engine, lambda c: _raw_adjustment(c, user, 500, approval))
    assert "booked before it expires" in str(err)


async def test_cancel_reason_is_final(app_engine: AsyncEngine) -> None:
    async with tx(app_engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn), status="LIVE")
        await conn.execute(
            text(
                "UPDATE drops SET status = 'CANCELLED', cancel_reason = 'the supplier failed us' WHERE id = "
                ":d"
            ),
            {"d": drop},
        )
    err = await _refused(
        app_engine,
        lambda c: c.execute(
            text("UPDATE drops SET cancel_reason = 'a rewritten reason' WHERE id = :d"), {"d": drop}
        ),
    )
    assert "final once set" in str(err)
