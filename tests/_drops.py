"""Test helpers for B05: products and drops inserted straight into the DB (as the app role), on the DB clock.

Products have no API yet (A1), so every B05 test creates them here. Drops are usually created through the
admin API (`tests/_api.py` helpers); these raw inserts are for states the API can't reach yet (LIVE, CLOSED)
or for guard tests.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.lifecycle import ALLOWED_TRANSITIONS
from app.shared.db import create_engine, db_now_ms
from app.shared.ids import uuid7

DEFAULT_PHASES: tuple[tuple[int, int], ...] = ((0, 300), (1200, 180), (2100, 60), (2700, 30))
IMAGE = "https://cdn.drop.example/p/galaxy-a17.webp"


def phases_json(
    phases: tuple[tuple[int, int], ...] = DEFAULT_PHASES, kinds: tuple[str | None, ...] | None = None
) -> str:
    """B26b: `kinds` stores a kind with each phase (as `make seed` and, since B26c, admin create; a None is a
    stored null, a partial set only SQL can make); without, it is stored as before B26c."""
    if kinds is None:
        return json.dumps([{"from_s": f, "reset_s": r} for f, r in phases])
    return json.dumps(
        [{"from_s": f, "reset_s": r, "kind": k} for (f, r), k in zip(phases, kinds, strict=True)]
    )


async def insert_product(
    conn: AsyncConnection,
    *,
    name: str = "Galaxy A17",
    cost_santim: int = 3_300_000,
    images: list[str] | None = None,
    condition: str = "NEW",
    specs: dict[str, Any] | None = None,
    category: str = "PHONE",
    image_small: str | None = None,
    image_medium: str | None = None,
    kind: str | None = None,
    items: list[dict[str, Any]] | None = None,
) -> uuid.UUID:
    """B19a: `category`, `image_small` and `image_medium` (0015); the sizes are left out unless given. B33
    (0025): `kind` and `items` only when given (else the columns' defaults: a PRODUCT with `[]`)."""
    pid = uuid7()
    kit_cols, kit_values = ("", "") if kind is None else (", kind, items", ", :kind, CAST(:items AS jsonb)")
    await conn.execute(
        text(
            "INSERT INTO products (id, name, specs, condition, cost_santim, reference_price_santim, "
            "reference_evidence, retailer_reference, stock, images, warranty, delivery_terms, "
            f"reference_source, category, image_small, image_medium{kit_cols}) VALUES (:id, :n, "
            "CAST(:specs AS jsonb), :cond, :c, :ref, CAST('{}' AS jsonb), 'Addis retailer', 1, :images, "
            "'12 months', 'Free delivery in Addis Ababa', 'Avg of 3 Addis retailers, 12 Nov', :cat, :small, "
            f":medium{kit_values})"
        ),
        {
            "id": pid,
            "n": name,
            "specs": json.dumps({"storage": "128 GB"} if specs is None else specs),
            "cond": condition,
            "c": cost_santim,
            "ref": cost_santim + cost_santim // 5,
            "images": [IMAGE] if images is None else images,
            "cat": category,
            "small": image_small,
            "medium": image_medium,
            "kind": kind,
            "items": json.dumps(items or []),
        },
    )
    return pid


async def insert_drop(
    conn: AsyncConnection,
    product_id: uuid.UUID,
    *,
    status: str = "SCHEDULED",
    start_in: timedelta = timedelta(hours=2),
    opens_before_start: timedelta = timedelta(days=1),
    entry_fee_santim: int = 1000,
    ladder: tuple[int, ...] = DEFAULT_LADDER_SANTIM,
    phases: tuple[tuple[int, int], ...] = DEFAULT_PHASES,
    kinds: tuple[str | None, ...] | None = None,
    start_at: datetime | None = None,
    min_registrations: int = 2,
    max_duration_s: int = 10800,
    code: str | None = None,
) -> tuple[uuid.UUID, datetime]:
    """A drop on the DB clock: `start_at = now + start_in` (or `start_at`). Returns (id, start_at). B19a:
    `code` sets the drop's code (else the database draws one, 0015's default)."""
    did = uuid7()
    if start_at is None:
        start_at = await db_now_ms(conn) + start_in
    await conn.execute(
        text(
            "INSERT INTO drops (id, product_id, status, registration_opens_at, start_at, fee_ladder_santim, "
            "phases, max_duration_s, min_registrations, entry_fee_santim, code) "
            "VALUES (:id, :p, :s, :opens, :start, :ladder, CAST(:phases AS jsonb), :max_s, :min_reg, :fee, "
            "coalesce(CAST(:code AS text), drop_code()))"
        ),
        {
            "id": did,
            "p": product_id,
            "s": status,
            "opens": start_at - opens_before_start,
            "start": start_at,
            "ladder": list(ladder),
            "phases": phases_json(phases, kinds),
            "fee": entry_fee_santim,
            "max_s": max_duration_s,
            "min_reg": min_registrations,
            "code": code,
        },
    )
    return did, start_at


def status_path(start: str, target: str) -> list[str]:
    """The shortest walk of lifecycle transitions from `start` to `target` (B07: migration 0005 refuses any
    other status change), excluding `start`. Raises if `target` can't be reached."""
    paths: dict[str, list[str]] = {start: []}
    queue = [start]
    while queue:
        current = queue.pop(0)
        if current == target:
            return paths[current]
        for nxt in sorted(ALLOWED_TRANSITIONS[current]):
            if nxt not in paths:
                paths[nxt] = [*paths[current], nxt]
                queue.append(nxt)
    raise ValueError(f"{target} can't be reached from {start}")


async def move_status(conn: AsyncConnection, drop_id: uuid.UUID, target: str) -> None:
    """Walk a drop to `target` through real transitions (test setup for states the API can't reach yet). A
    drop entering LIVE without a start gets `started_at = start_at` and a 5-minute deadline."""
    current = (
        await conn.execute(text("SELECT status FROM drops WHERE id = :d FOR UPDATE"), {"d": drop_id})
    ).scalar_one()
    for status in status_path(str(current), target):
        await conn.execute(
            text(
                "UPDATE drops SET status = :s, "
                "started_at = CASE WHEN :s = 'LIVE' THEN coalesce(started_at, start_at) ELSE started_at END, "
                "deadline_at = CASE WHEN :s = 'LIVE' "
                "THEN coalesce(deadline_at, start_at + interval '300 seconds') ELSE deadline_at END "
                "WHERE id = :d"
            ),
            {"s": status, "d": drop_id},
        )


# B25d (0024, plan D4): the guards an old row passes only with them off: the old gate's SCHEDULED → POSTPONED
# (`guard_drop_status` refuses it since 0024) and a spend refund for a drop that is not CANCELLED
STATUS_GUARD: Final = ("drops", "drops_status_guard")
REFUND_GUARD: Final = ("ledger_entries", "ledger_entries_refund_needs_cancel")


@asynccontextmanager
async def as_migrator_without(
    engine: AsyncEngine, *guards: tuple[str, str]
) -> AsyncIterator[AsyncConnection]:
    """A transaction as the migrator (the tables' owner) on `engine`'s database, with these `(table, trigger)`
    guards off for it alone and every other guard on (B25d plan D4, as `test_invariants._tamper`): for rows
    the code may no longer write (old data, forged rows for the invariants). `ALTER TABLE … DISABLE TRIGGER`
    is transactional and the trigger is enabled again before the commit, so no other session sees it off (it
    holds the table in SHARE ROW EXCLUSIVE mode meanwhile). `engine` may be any role's: only its database is
    used. For setup with no concurrent writer on those tables: its locks come in the bid path's opposite order
    (the tables, then the drop row), so a bid running alongside could deadlock with it (`lock_timeout` 5 s
    turns a wait into a failure, never a hang)."""
    from tests._db import role_url  # here: tests/_db pulls in alembic and pytest fixtures

    url = role_url(
        engine.url.render_as_string(hide_password=False), "drop_migrator", engine.url.database or "drop"
    )
    migrator = create_engine(url, pool_size=1, max_overflow=0)
    try:
        async with migrator.begin() as conn:
            await conn.execute(text("SET LOCAL lock_timeout = '5s'"))  # fail, never hang, behind a held lock
            for table, trigger in guards:
                await conn.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}"))
            yield conn
            for table, trigger in guards:
                await conn.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}"))
    finally:
        await migrator.dispose()


async def legacy_gate_postpone(engine: AsyncEngine, drop_id: uuid.UUID, *, events: bool = True) -> int:
    """B25a (plan D7): what the old T−30 funding gate wrote when it postponed a drop, for tests of the readers
    of such old rows (staging has them; the gate is gone, O6). In its own transaction, under the drop's lock:
    POSTPONED with `funding_checked_at`, every paid entry refunded (`ENTRY_FEE_REFUND` naming its debit, the
    limit room given back), the registrations REFUNDED, outbox `postponed` (no start) and `drop.postponed`,
    audit `drop.postponed` (ENGINE). A frozen copy of the removed `lifecycle._gate`; returns the santim
    refunded. `events=False` leaves the two outbox events out: the gate's `postponed` has no `startAt`, which
    the WS schema requires since 0.13.34, so a test whose sockets validate every frame makes the old row
    without it (an old event was relayed long ago).

    B25d (0024): the database refuses both the move to POSTPONED and those refunds now, so the old row is
    written as the migrator with those two guards off for this transaction (`as_migrator_without`); every
    other guard (the mirrored reversal, the wallet, the registration guard) still checks it. `engine` is any
    engine on the test database."""
    from app.modules.audit.interface import write as audit_write
    from app.modules.registrations.interface import lock_for_refund, mark_refunded
    from app.modules.wallet.interface import LedgerType, RefType, refund_spend
    from app.shared.outbox import DROPS_TOPIC, drop_topic, enqueue

    async with as_migrator_without(engine, STATUS_GUARD, REFUND_GUARD) as conn:
        drop = (
            await conn.execute(
                text("SELECT status, last_seq, min_registrations FROM drops WHERE id = :d FOR UPDATE"),
                {"d": drop_id},
            )
        ).one()
        assert drop.status == "SCHEDULED", drop.status
        now = await db_now_ms(conn)
        await conn.execute(
            text(
                "UPDATE drops SET status = 'POSTPONED', "
                "funding_checked_at = coalesce(funding_checked_at, :now), version = version + 1 WHERE id = :d"
            ),
            {"d": drop_id, "now": now},
        )
        registrations = await lock_for_refund(conn, drop_id)
        refunds = refunded = 0
        for reg in registrations:
            if reg.entry_ledger_entry_id is not None:
                await refund_spend(
                    conn,
                    reg.user_id,
                    reg.entry_fee_santim,
                    LedgerType.ENTRY_FEE_REFUND,
                    RefType.REGISTRATION,
                    drop_id,
                    f"refund:{reg.entry_ledger_entry_id}",
                    reverses=reg.entry_ledger_entry_id,
                    charged_at=reg.registered_at,
                )
                refunds, refunded = refunds + 1, refunded + int(reg.entry_fee_santim)
            await mark_refunded(conn, drop_id, reg.user_id)
        if events:
            payload = {"type": "postponed", "dropId": str(drop_id), "seq": drop.last_seq}
            await enqueue(conn, drop_topic(drop_id), payload)
            await enqueue(conn, DROPS_TOPIC, {"type": "drop.postponed", "dropId": str(drop_id)})
        await audit_write(
            conn,
            actor_type="ENGINE",
            actor_id=None,
            action="drop.postponed",
            entity="drop",
            entity_id=drop_id,
            data={
                "registered": len(registrations),
                "minRegistrations": int(drop.min_registrations),
                "refunds": refunds,
                "refundedSantim": refunded,
            },
        )
    return refunded


async def cancelled_drop(conn: AsyncConnection, *, entry_fee_santim: int = 1000) -> uuid.UUID:
    """B25d: a CANCELLED drop (inserted so: 0005's guard sees updates only), for a test that books a spend
    refund for some other rule (the cap, the ceiling, the flags): 0024 books one only for a cancelled drop."""
    drop, _ = await insert_drop(
        conn, await insert_product(conn), status="CANCELLED", entry_fee_santim=entry_fee_santim
    )
    return drop


async def insert_bid_row(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    user_id: uuid.UUID,
    debit_id: uuid.UUID,
    *,
    bid_id: uuid.UUID,
    fee_santim: int,
    bid_number: int = 1,
) -> None:
    """B25d: the `bids` row a BALANCE `BID_DEBIT` paid for (its `ref_id` is `bid_id`), straight into the table
    (no bid path, no hash chain: placeholder hashes), so a test can book that fee's `DROP_CANCEL_REFUND`: 0024
    finds the refund's drop through this row. `seq` is the bid number."""
    await conn.execute(
        text(
            "INSERT INTO bids (id, drop_id, seq, user_id, handle, bid_number, fee_santim, paid_with, "
            "ledger_entry_id, accepted_at, deadline_after, prev_hash, hash) VALUES (:b, :d, :seq, :u, "
            "'Test_1', :n, :fee, 'BALANCE', :l, date_trunc('milliseconds', clock_timestamp()), "
            "date_trunc('milliseconds', clock_timestamp()) + interval '5 minutes', :h, :h)"
        ),
        {
            "b": bid_id,
            "d": drop_id,
            "seq": bid_number,
            "n": bid_number,
            "u": user_id,
            "fee": fee_santim,
            "l": debit_id,
            "h": b"\x00" * 32,
        },
    )
