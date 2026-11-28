"""`GET /wallet` and `GET /wallet/ledger` (F1; contract 0.9.1; B24's presentation and filters: 0.13.12).

Reads only, each in one snapshot, and only ever the caller's own rows. The router composes other modules
through their interfaces; `wallet.interface` doesn't import it, so nothing cycles. A ledger line's drop, bid
and reference come from the page statement itself (`repo._PAGE_HEAD`), so `q` searches what is shown.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Query, Request

from app.core.ledger_labels import (
    Q_MAX_LEN,
    Q_PATTERN,
    LedgerGroup,
    group_types,
    ledger_group,
    ledger_label,
    reference_prefix,
)
from app.core.money import BALANCE_CAP_SANTIM
from app.modules.auth.interface import CurrentUserDep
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
        topups = await topups_now(conn, user.user_id, balance, now)
    return WalletOut(
        balance_santim=int(balance),
        balance_cap_santim=int(BALANCE_CAP_SANTIM),
        free_tokens=0,  # deprecated, always 0 (B18a: paid bids only)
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
    group: Annotated[LedgerGroup | None, Query()] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=Q_MAX_LEN, pattern=Q_PATTERN)] = None,
) -> LedgerPageOut:
    before = decode_cursor(cursor)
    types = None if group is None else [service.LedgerType(t) for t in group_types(group)]
    prefix = None if q is None else reference_prefix(q)
    async with snapshot(engine_of(request)) as conn:
        lines, next_before = await service.ledger_page(
            conn, user.user_id, before_version=before, types=types, prefix=prefix
        )
        locale = await locale_of(conn, user.user_id)
    items = [
        LedgerEntryOut(
            id=line.id,
            type=line.type,
            amount_santim=int(line.amount_santim),
            balance_after_santim=int(line.balance_after_santim),
            created_at=line.created_at,
            label=ledger_label(
                line.type.value, locale, bid_number=line.bid_number, product=line.product_name
            ),
            drop_id=line.drop_id,
            group=ledger_group(line.type.value),
            reference=line.reference,
            drop_code=line.drop_code,
            product_name=line.product_name,
            bid_number=line.bid_number,
        )
        for line in lines
    ]
    return LedgerPageOut(items=items, next_cursor=None if next_before is None else str(next_before))
