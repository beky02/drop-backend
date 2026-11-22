"""Create and poll top-up orders (TDD §2.2 steps 1, 2 and 5; plan §3.1; review R4, R5).

`create_topup` is two short transactions around the telebirr call, never one around it (rule 3):

1. key lock → replay → the order this key already made, or a new PENDING one within the per-user limits,
   with the key bound to it (new ones one at a time per user: an open order takes up room, ADR-016).
   Either way **every check** (flag, break, final phase, cap) runs if a payment sheet could follow;
2. `create_order` at telebirr, with no transaction open. It carries the order's 15-minute expiry;
3. key lock → replay (a concurrent retry may have finished first) → the checks again → store the 201.

An order that is paid, closed or past its expiry gets no sheet (and needs no checks). A stored 201 replays as
it was (rule 5) with one exception (R9, B09e): its `telebirrPayload` is null unless that sheet is payable and
allowed now, by the same checks. A rule's refusal is then that null, never a 409. Nothing stored changes.

A failure between them leaves a PENDING order that moved no money. The same Idempotency-Key continues it
(telebirr's create is idempotent on our order id); otherwise it expires after 24 h.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.clock import from_ms, to_ms
from app.core.money import Santim
from app.core.payments import (
    first_check_at,
    fits_under_cap,
    in_final_phase,
    new_order_wait_ms,
    new_orders_since,
    payable,
    payable_until,
)
from app.modules.drops.interface import running
from app.modules.flags.interface import FlagKey, require
from app.modules.limits.interface import assert_can_play
from app.modules.registrations.interface import registered_among
from app.modules.topups import repo
from app.modules.topups.payments import WAITING, credit_key, occupied
from app.modules.topups.schemas import TopupOrderOut
from app.modules.wallet.interface import entry_for_key
from app.shared.db import db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import StoredResponse, claim, lock_key, replay, store
from app.shared.ids import uuid7
from app.shared.logging import get_logger
from app.shared.ports import CreateOrderRequest, TelebirrError, TelebirrPort
from app.shared.ratelimit import retry_after_s

log = get_logger(__name__)

ORDER_TITLE: Final = "DROP top-up"
# An advisory lock per user, in the idempotency lock space: never a client's key (those are UUIDs).
NEW_ORDERS_LOCK: Final = "topups"


@dataclass(frozen=True, slots=True)
class OrderLimits:
    """Review R4: how many new orders one user may create."""

    window_max: int  # in 15 minutes
    day_max: int  # in an Addis day


@dataclass(frozen=True, slots=True)
class TopupCommand:
    user_id: uuid.UUID
    amount_santim: Santim
    key: str  # the Idempotency-Key, lower case
    request_hash: bytes
    notify_url: str
    limits: OrderLimits


def _key_reused() -> ProblemError:
    return ProblemError(ErrorCode.VALIDATION, 422, "Idempotency-Key was already used for a different request")


async def _assert_not_final_phase(conn: AsyncConnection, user_id: uuid.UUID, now: datetime) -> None:
    """PRD §7.2, plan D6: "top up before, not in the heat of the moment"."""
    live = await running(conn)
    if not live:
        return
    mine = await registered_among(conn, user_id, [drop.id for drop in live])
    for drop in live:
        if drop.id in mine and in_final_phase(
            started_at=to_ms(drop.started_at),
            paused_total_ms=drop.paused_total_ms,
            paused_at=None if drop.paused_at is None else to_ms(drop.paused_at),
            now=to_ms(now),
            phases=drop.phases,
        ):
            raise ProblemError(
                ErrorCode.TOPUP_CLOSED_FINAL_PHASE, 409, "top-ups are closed in the final phase of your drop"
            )


async def _assert_may_pay(
    conn: AsyncConnection, cmd: TopupCommand, now: datetime, order_id: uuid.UUID | None
) -> None:
    """Everything that must hold when a payment sheet goes out. `order_id`: its own, which doesn't count
    against its room."""
    await require(conn, FlagKey.TOPUP_ENABLED)  # for a new order the 0002 trigger is the backstop
    await assert_can_play(conn, cmd.user_id, now)  # plan D7
    await _assert_not_final_phase(conn, cmd.user_id, now)
    if not fits_under_cap(await occupied(conn, cmd.user_id, now, order_id), cmd.amount_santim):
        raise ProblemError(ErrorCode.BALANCE_CAP, 409, "this top-up would pass the balance cap")


def _can_be_paid(order: Row[Any], now: datetime) -> bool:
    return bool(order.status == "PENDING" and payable(to_ms(order.created_at), to_ms(now)))


async def _new_order(conn: AsyncConnection, cmd: TopupCommand) -> Row[Any]:
    """The caller holds NEW_ORDERS_LOCK."""
    now = await db_now_ms(conn)
    limits = cmd.limits
    recent = await repo.orders_since(
        conn,
        cmd.user_id,
        from_ms(new_orders_since(to_ms(now))),
        max(limits.window_max, limits.day_max),
    )
    wait_ms = new_order_wait_ms(
        [to_ms(at) for at in recent], to_ms(now), window_max=limits.window_max, day_max=limits.day_max
    )
    if wait_ms:
        raise ProblemError(
            ErrorCode.RATE_LIMITED,
            429,
            "too many new top-ups, retry later",
            retry_after=retry_after_s(wait_ms),
        )
    order_id = uuid7()
    await repo.insert_order(
        conn,
        order_id=order_id,
        user_id=cmd.user_id,
        amount=int(cmd.amount_santim),
        now=now,
        key=cmd.key,
        req_hash=cmd.request_hash,
        next_check=from_ms(first_check_at(to_ms(now))),
    )
    await claim(conn, cmd.user_id, cmd.key, cmd.request_hash)  # the key is this order's from here (X11)
    created = await repo.user_order(conn, cmd.user_id, order_id)
    if created is None:  # pragma: no cover - inserted above in this transaction
        raise RuntimeError("top-up order vanished")
    return created


async def _order_for(conn: AsyncConnection, cmd: TopupCommand) -> tuple[Row[Any], bool]:
    """The order this key already made, or a new one; and whether to ask telebirr for its sheet."""
    existing = await repo.order_by_key(conn, cmd.user_id, cmd.key)
    if existing is not None and bytes(existing.request_hash) != cmd.request_hash:
        raise _key_reused()
    if existing is None:
        await lock_key(conn, cmd.user_id, NEW_ORDERS_LOCK)  # concurrent creates share neither room nor a slot
    now = await db_now_ms(conn)
    if existing is not None and not _can_be_paid(existing, now):
        return existing, False  # nothing left to pay: nothing to check
    await _assert_may_pay(conn, cmd, now, None if existing is None else existing.id)
    return existing if existing is not None else await _new_order(conn, cmd), True


async def _out(
    conn: AsyncConnection, order: Row[Any], payload: Mapping[str, str] | None = None
) -> TopupOrderOut:
    credited = None
    if order.status == "PAID" and order.credit_outcome != WAITING:
        credited = await entry_for_key(conn, order.user_id, credit_key(order.id))
    return TopupOrderOut(
        id=order.id,
        amount_santim=int(order.amount_santim),
        status=order.status,
        payable_until=from_ms(payable_until(to_ms(order.created_at))),
        telebirr_payload=None if payload is None else dict(payload),
        balance_after_santim=None if credited is None else int(credited.balance_after_santim),
        not_credited_reason="BALANCE_CAP" if order.credit_outcome == WAITING else None,
    )


async def _sheet_allowed(conn: AsyncConnection, cmd: TopupCommand) -> bool:
    """Whether this key's stored sheet may go out again now."""
    order = await repo.order_by_key(conn, cmd.user_id, cmd.key)
    if order is None:  # pragma: no cover - a stored top-up has its order
        return False
    now = await db_now_ms(conn)
    if not _can_be_paid(order, now):
        return False
    try:
        await _assert_may_pay(conn, cmd, now, order.id)
    except ProblemError as err:
        if err.status != 409:
            raise
        return False
    return True


async def _replayed(conn: AsyncConnection, cmd: TopupCommand) -> StoredResponse | None:
    """The stored answer as it was, except a sheet that mustn't go out now (R9: rule 5's one exception)."""
    stored = await replay(conn, cmd.user_id, cmd.key, cmd.request_hash)
    if stored is None or stored.body["telebirrPayload"] is None or await _sheet_allowed(conn, cmd):
        return stored
    return StoredResponse(stored.status_code, {**stored.body, "telebirrPayload": None})


async def create_topup(
    engine: AsyncEngine,
    telebirr: TelebirrPort,
    cmd: TopupCommand,
    *,
    call_slot: Callable[[], AbstractAsyncContextManager[None]],
) -> StoredResponse:
    async with tx(engine) as conn:
        await lock_key(conn, cmd.user_id, cmd.key)
        stored = await _replayed(conn, cmd)
        if stored is not None:
            return stored
        order, wants_sheet = await _order_for(conn, cmd)

    payload: Mapping[str, str] | None = None
    if wants_sheet:
        request = CreateOrderRequest(
            order.id,
            int(order.amount_santim),
            ORDER_TITLE,
            cmd.notify_url,
            from_ms(payable_until(to_ms(order.created_at))),
        )
        try:
            async with call_slot():
                payload = (await telebirr.create_order(request)).bridge_payload
        except TelebirrError as exc:
            log.warning("topups.create_order_failed", error=type(exc).__name__)
            raise ProblemError(
                ErrorCode.INTERNAL, 502, "telebirr could not be reached; retry with the same key"
            ) from None

    async with tx(engine) as conn:
        await lock_key(conn, cmd.user_id, cmd.key)
        stored = await _replayed(conn, cmd)
        if stored is not None:
            return stored
        current = await repo.user_order(conn, cmd.user_id, order.id)
        if current is None:  # pragma: no cover - committed above; orders are never deleted
            raise RuntimeError("top-up order vanished")
        now = await db_now_ms(conn)
        if payload is not None:
            if _can_be_paid(current, now):
                await _assert_may_pay(conn, cmd, now, order.id)  # changed during the call: no sheet goes out
            else:
                payload = None  # paid, closed or expired meanwhile: nothing left to pay
        body = (await _out(conn, current, payload)).model_dump(mode="json", by_alias=True)
        await store(conn, cmd.user_id, cmd.key, cmd.request_hash, 201, body)
    return StoredResponse(201, body)


async def get_topup(conn: AsyncConnection, user_id: uuid.UUID, order_id: uuid.UUID) -> TopupOrderOut:
    order = await repo.user_order(conn, user_id, order_id)
    if order is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such top-up")
    return await _out(conn, order)
