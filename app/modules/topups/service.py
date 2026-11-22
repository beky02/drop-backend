"""Create and poll top-up orders (TDD §2.2 steps 1, 2 and 5; plan §3.1).

`create_topup` is two short transactions around the telebirr call, never one around it (rule 3):

1. key lock → replay → the order this key already made, or else the checks (flag, break, final phase, cap)
   and a new PENDING order;
2. `create_order` at telebirr, with no transaction open;
3. key lock → replay (a concurrent retry may have finished first) or store the 201.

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
from app.core.payments import first_check_at, fits_under_cap, in_final_phase, payable_until
from app.modules.drops.interface import running
from app.modules.flags.interface import FlagKey, require
from app.modules.limits.interface import assert_can_play
from app.modules.registrations.interface import registered_among
from app.modules.topups import repo
from app.modules.topups.payments import OVER_CAP, credit_key, occupied
from app.modules.topups.schemas import TopupOrderOut
from app.modules.wallet.interface import entry_for_key, get_balance
from app.shared.db import db_now_ms, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import StoredResponse, claim, lock_key, replay, store
from app.shared.ids import uuid7
from app.shared.logging import get_logger
from app.shared.ports import CreateOrderRequest, TelebirrError, TelebirrPort

log = get_logger(__name__)

ORDER_TITLE: Final = "DROP top-up"


@dataclass(frozen=True, slots=True)
class TopupCommand:
    user_id: uuid.UUID
    amount_santim: Santim
    key: str  # the Idempotency-Key, lower case
    request_hash: bytes
    notify_url: str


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


async def _order_for(conn: AsyncConnection, cmd: TopupCommand) -> Row[Any]:
    """The order this key already made, or a new PENDING one once the checks pass."""
    existing = await repo.order_by_key(conn, cmd.user_id, cmd.key)
    if existing is not None:
        if bytes(existing.request_hash) != cmd.request_hash:
            raise _key_reused()
        if existing.status == "PENDING":  # a retry still needs the flag before it gets a payload
            await require(conn, FlagKey.TOPUP_ENABLED)
        return existing
    await require(conn, FlagKey.TOPUP_ENABLED)  # the 0002 trigger is the backstop
    now = await db_now_ms(conn)
    await assert_can_play(conn, cmd.user_id, now)  # plan D7
    await _assert_not_final_phase(conn, cmd.user_id, now)
    balance = await get_balance(conn, cmd.user_id)
    if not fits_under_cap(await occupied(conn, cmd.user_id, balance), cmd.amount_santim):
        raise ProblemError(ErrorCode.BALANCE_CAP, 409, "this top-up would pass the balance cap")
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


async def _out(
    conn: AsyncConnection, order: Row[Any], payload: Mapping[str, str] | None = None
) -> TopupOrderOut:
    credited = None
    if order.status == "PAID" and order.credit_outcome != OVER_CAP:
        credited = await entry_for_key(conn, order.user_id, credit_key(order.id))
    return TopupOrderOut(
        id=order.id,
        amount_santim=int(order.amount_santim),
        status=order.status,
        payable_until=from_ms(payable_until(to_ms(order.created_at))),
        telebirr_payload=None if payload is None else dict(payload),
        balance_after_santim=None if credited is None else int(credited.balance_after_santim),
        not_credited_reason="BALANCE_CAP" if order.credit_outcome == OVER_CAP else None,
    )


async def create_topup(
    engine: AsyncEngine,
    telebirr: TelebirrPort,
    cmd: TopupCommand,
    *,
    call_slot: Callable[[], AbstractAsyncContextManager[None]],
) -> StoredResponse:
    async with tx(engine) as conn:
        await lock_key(conn, cmd.user_id, cmd.key)
        stored = await replay(conn, cmd.user_id, cmd.key, cmd.request_hash)
        if stored is not None:
            return stored
        order = await _order_for(conn, cmd)

    payload: Mapping[str, str] | None = None
    if order.status == "PENDING":
        request = CreateOrderRequest(order.id, int(order.amount_santim), ORDER_TITLE, cmd.notify_url)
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
        stored = await replay(conn, cmd.user_id, cmd.key, cmd.request_hash)
        if stored is not None:
            return stored
        current = await repo.user_order(conn, cmd.user_id, order.id)
        if current is None:  # pragma: no cover - committed above; orders are never deleted
            raise RuntimeError("top-up order vanished")
        if current.status == "PENDING":
            await require(conn, FlagKey.TOPUP_ENABLED)  # switched OFF during the call: no payload goes out
        else:
            payload = None  # paid or closed meanwhile: nothing left to pay
        body = (await _out(conn, current, payload)).model_dump(mode="json", by_alias=True)
        await store(conn, cmd.user_id, cmd.key, cmd.request_hash, 201, body)
    return StoredResponse(201, body)


async def get_topup(conn: AsyncConnection, user_id: uuid.UUID, order_id: uuid.UUID) -> TopupOrderOut:
    order = await repo.user_order(conn, user_id, order_id)
    if order is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such top-up")
    return await _out(conn, order)
