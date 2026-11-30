"""The private `you` event (TDD §6.2 + v1.1; `ws-events.schema.json#/$defs/you`), without `serverTime`.

Two builders, both for the outbox topic `user.<id>` (plan D7):
- `bidder_you`: the bidder's, from what the bid transaction already knows (no reads), written in the bid's own
  statement, so it commits with the bid;
- `you_payload`: anyone's, read without locks through the owning modules' interfaces. The previous leader's
  is built with it in a small transaction right after the bid commits; B08 builds the snapshot's `you` with
  it. B08 adds `serverTime` when sending.

`seq` is the bid sequence the event describes. Two bids committing close together can write their `you` events
out of order, so a client applies a `you` only if its `seq` is not older than the last one it applied.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.fees import gross_spend, next_fee
from app.core.hashchain import iso_ms
from app.core.money import Santim
from app.modules.limits.interface import limits_view
from app.modules.registrations.interface import member_state
from app.modules.wallet.interface import get_balance


def bidder_you(
    *,
    drop_id: uuid.UUID,
    seq: int,
    ladder: tuple[Santim, ...],
    entry_fee_santim: Santim,
    bids_used: int,
    bid_fees_santim: Santim,
    balance_santim: int,
    today_spent_santim: Santim,
    daily_limit_santim: Santim,
    month_spent_santim: Santim,
    monthly_limit_santim: Santim,
    break_until: datetime | None,
) -> dict[str, Any]:
    """The bidder's `you` right after an accepted bid: the leader. `break_until`: the break still running at
    the bid's `now`, None with safer play on (the play gate just passed); with it off, a break doesn't stop
    the bid, and the `you` shows it as `/me` does (B20c plan D8)."""
    fee = next_fee(bids_used, ladder)
    return {
        "type": "you",
        "dropId": str(drop_id),
        "seq": seq,
        "isRegistered": True,
        "entryPaidSantim": int(entry_fee_santim),
        "bidsUsed": bids_used,
        "spentSantim": int(gross_spend(int(entry_fee_santim), int(bid_fees_santim))),  # B22g
        "nextBidNumber": None if fee is None else bids_used + 1,
        "nextFeeSantim": None if fee is None else int(fee),
        "balanceSantim": int(balance_santim),
        "freeTokens": 0,  # deprecated, always 0 (B18a: paid bids only)
        "maxBids": len(ladder),  # B20a: the ladder's length
        "isLeader": True,
        "todaySpentSantim": int(today_spent_santim),
        "dailyLimitSantim": int(daily_limit_santim),
        "monthSpentSantim": int(month_spent_santim),
        "monthlyLimitSantim": int(monthly_limit_santim),
        "breakUntil": None if break_until is None else iso_ms(break_until),
    }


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
    """`now` is the DB clock (counters are per Addis day/month)."""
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
        "freeTokens": 0,  # deprecated, always 0 (B18a: paid bids only)
        "maxBids": len(ladder),  # B20a: the ladder's length
        "isLeader": leader_user_id == user_id,
        "todaySpentSantim": int(view.today_spent_santim),
        "dailyLimitSantim": int(view.limits.daily),
        "monthSpentSantim": int(view.month_spent_santim),
        "monthlyLimitSantim": int(view.limits.monthly),
        "breakUntil": None if view.break_until is None else iso_ms(view.break_until),
    }
