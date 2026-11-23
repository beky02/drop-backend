"""`GET /wallet` and `GET /wallet/ledger` (F1; contract 0.9.1).

Reads only, each in one snapshot, and only ever the caller's own rows. The router composes other modules
through their interfaces; `wallet.interface` doesn't import it, so nothing cycles.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Query, Request

from app.core.ledger_labels import ledger_label
from app.core.money import BALANCE_CAP_SANTIM
from app.modules.auth.interface import CurrentUserDep
from app.modules.bids.interface import bid_labels
from app.modules.drops.interface import product_names
from app.modules.free_tokens.interface import count_usable
from app.modules.limits.interface import effective_limits, spent_now
from app.modules.topups.interface import topups_now
from app.modules.users.interface import locale_of
from app.modules.wallet import service
from app.modules.wallet.schemas import LedgerEntryOut, LedgerPageOut, WalletOut
from app.shared.db import db_now_ms, engine_of, snapshot
from app.shared.errors import ErrorCode, ProblemError
from app.shared.json_body import JsonRoute

router = APIRouter(tags=["wallet"], route_class=JsonRoute)

CURSOR_MAX_LEN: Final = 64
_MAX_DIGITS: Final = 10


def decode_cursor(cursor: str | None) -> int:
    if cursor is None:
        return service.NEWEST
    if cursor.isascii() and cursor.isdigit() and len(cursor) <= _MAX_DIGITS:
        version = int(cursor)
        if str(version) == cursor and 1 <= version <= service.NEWEST:
            return version
    raise ProblemError(
        ErrorCode.VALIDATION,
        422,
        "unknown cursor",
        errors=[{"loc": ["query", "cursor"], "msg": "unknown cursor", "type": "cursor"}],
    )


@router.get("/wallet", response_model=WalletOut)
async def get_wallet(request: Request, user: CurrentUserDep) -> WalletOut:
    async with snapshot(engine_of(request)) as conn:
        now = await db_now_ms(conn)
        balance = await service.get_balance(conn, user.user_id)
        today, _month = await spent_now(conn, user.user_id, now)
        limits = await effective_limits(conn, user.user_id, now)
        tokens = await count_usable(conn, user.user_id, now)
        topups = await topups_now(conn, user.user_id, balance, now)
    return WalletOut(
        balance_santim=int(balance),
        balance_cap_santim=int(BALANCE_CAP_SANTIM),
        free_tokens=tokens,
        today_spent_santim=int(today),
        daily_limit_santim=int(limits.daily_limit_santim),
        waiting_topup_santim=int(topups.waiting_santim),
        topup_room_santim=int(topups.room_santim),
    )


@router.get("/wallet/ledger", response_model=LedgerPageOut)
async def get_ledger(
    request: Request,
    user: CurrentUserDep,
    cursor: Annotated[str | None, Query(max_length=CURSOR_MAX_LEN)] = None,
) -> LedgerPageOut:
    before = decode_cursor(cursor)
    async with snapshot(engine_of(request)) as conn:
        entries, next_before = await service.ledger_page(conn, user.user_id, before_version=before)
        locale = await locale_of(conn, user.user_id)
        bid_ids = {e.ref_id for e in entries if e.ref_type is service.RefType.BID}
        bids = await bid_labels(conn, user.user_id, bid_ids)
        # a registration's ref is its drop (B03 plan K3)
        drop_ids = {e.ref_id for e in entries if e.ref_type is service.RefType.REGISTRATION}
        drop_ids |= {bid.drop_id for bid in bids.values()}
        products = await product_names(conn, drop_ids)
    items: list[LedgerEntryOut] = []
    for entry in entries:
        bid = bids.get(entry.ref_id) if entry.ref_type is service.RefType.BID else None
        drop_id = entry.ref_id if entry.ref_type is service.RefType.REGISTRATION else None
        if bid is not None:
            drop_id = bid.drop_id
        label = ledger_label(
            entry.type.value,
            locale,
            bid_number=None if bid is None else bid.bid_number,
            product=None if drop_id is None else products.get(drop_id),
        )
        items.append(
            LedgerEntryOut(
                id=entry.id,
                type=entry.type,
                amount_santim=int(entry.amount_santim),
                balance_after_santim=int(entry.balance_after_santim),
                created_at=entry.created_at,
                label=label,
                drop_id=drop_id,
            )
        )
    return LedgerPageOut(items=items, next_cursor=None if next_before is None else str(next_before))
