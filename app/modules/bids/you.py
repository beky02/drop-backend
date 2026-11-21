"""The private `you` event (TDD §6.2 + v1.1; `ws-events.schema.json#/$defs/you`), without `serverTime`.

Read without locks through the owning modules' interfaces. B06 writes it to the outbox (topic `user.<id>`)
for the bidder and the previous leader, in a small transaction right after the bid commits (plan D7). B08
builds the snapshot's `you` with the same function and adds `serverTime` when sending.

`seq` is the bid sequence the event describes. Two bids committing close together can write their `you` events
out of order, so a client applies a `you` only if its `seq` is not older than the last one it applied.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.hashchain import iso_ms
from app.core.money import Santim
from app.modules.free_tokens.interface import count_usable
from app.modules.limits.interface import limits_view
from app.modules.registrations.interface import member_state
from app.modules.wallet.interface import get_balance


async def you_payload(
    conn: AsyncConnection,
    *,
    drop_id: uuid.UUID,
    user_id: uuid.UUID,
    ladder: tuple[Santim, ...],
    leader_user_id: uuid.UUID | None,
    seq: int,
    now: datetime,
) -> dict[str, Any]:
    """`now` is the DB clock (counters are per Addis day/month; tokens expire)."""
    state = await member_state(conn, drop_id, user_id, ladder)
    view = await limits_view(conn, user_id, now)
    return {
        "type": "you",
        "dropId": str(drop_id),
        "seq": seq,
        "isRegistered": state.is_registered,
        "entryPaidSantim": int(state.entry_paid_santim),
        "bidsUsed": state.bids_used,
        "spentSantim": int(state.spent_santim),
        "nextBidNumber": state.next_bid_number,
        "nextFeeSantim": None if state.next_fee_santim is None else int(state.next_fee_santim),
        "balanceSantim": int(await get_balance(conn, user_id)),
        "freeTokens": await count_usable(conn, user_id, now),
        "isLeader": leader_user_id == user_id,
        "todaySpentSantim": int(view.today_spent_santim),
        "dailyLimitSantim": int(view.limits.daily),
        "monthSpentSantim": int(view.month_spent_santim),
        "monthlyLimitSantim": int(view.limits.monthly),
        "breakUntil": None if view.break_until is None else iso_ms(view.break_until),
    }
