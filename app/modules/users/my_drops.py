"""My drops (B22b; joint plan A8; contract `GET /me/drops`, `MyDropRow`): the caller's registrations, one
page of a tab, in the caller's REPEATABLE READ snapshot (plan D11). Read-only: no lock, no write, no clock
read.

- **The rows** are the caller's registrations (ACTIVE or REFUNDED: a left one is deleted) on drops whose
  product has an image (as every public read: create and publish refuse one without, `drops/repo.py`). The
  SQL reads `registrations`, `drops` and `products` directly, read-only, as `public_log/repo.py` and B22a's
  `inbox_repo.py` do (plan D1); nothing here is on the bid path (`app/modules/registrations` stays as it is).
- **`active`** (plan D2): SCHEDULED, LIVE and PAUSED; LIVE and PAUSED first (rank 0), then SCHEDULED (rank
  1); then the soonest `start_at`, then the drop id. The tab is the stored status: a LIVE drop past its
  deadline stays until the engine closes it.
- **`finished`** (plan D3): every other status but DRAFT, newest end first, then the drop id, both
  descending. The end is the reports rule (`reports/repo.py` `_ENDED`): `closed_at`; a cancel's first
  `drop.cancelled` audit time; the old POSTPONED's `funding_checked_at`; `start_at` if there is none (test
  data only), so the key is never null. Every one is millisecond-aligned (0001, 0003, 0005), so the cursor's
  ms is exact.
- **The cursor** (plan D10) is base64url JSON tied to its tab, at most 200 characters; anything else is 422
  `VALIDATION`. A drop that changes tab or rank between two pages may be missed or shown twice (the contract
  says so).
- **A row** (plan D4–D7, D9): `mine` from the registration as stored (`spent_santim` never goes down, so a
  refunded row keeps its figures); `outcome.refundedSantim` = entry + bid fees of a REFUNDED registration
  (what the cancel gave back: the entry and every balance bid fee, which is what `spent_santim` counts);
  `leaderHandle` the leader's current handle (`handles_of`, as `DropSummary.winnerHandle`) where the status
  shows one; `claimStatus` from `claims.interface.claim_statuses` (the award's winner, its status only).

Privacy (rule 11): only the caller's rows; another player appears by handle only; no phone, mask, name or
claim contact is read.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import from_ms, to_ms
from app.core.fees import gross_spend, max_spend, next_fee
from app.core.money import Santim
from app.modules.claims.interface import claim_statuses
from app.modules.drops.interface import WINNER_STATUSES
from app.modules.users.schemas import (
    MyDropMineOut,
    MyDropOutcomeOut,
    MyDropProductOut,
    MyDropRowOut,
    MyDropsOut,
)
from app.modules.users.service import handles_of
from app.shared.errors import ErrorCode, ProblemError

Tab = Literal["active", "finished"]

PAGE_SIZE: Final = 20  # the contract's `items` maxItems
CURSOR_MAX_LEN: Final = 200  # the contract's `cursor` maxLength
_CURSOR_MS_MAX: Final = 4_102_444_800_000  # 2100-01-01: no OverflowError → 500 (as the other cursors)
_TAB_KEY: Final[dict[Tab, str]] = {"active": "a", "finished": "f"}

RUNNING: Final = frozenset({"LIVE", "PAUSED"})
# The drops with a winner: the public rule (`DropSummary.winnerHandle`), one constant (security NIT 4)
LEADER_SHOWN: Final = RUNNING | WINNER_STATUSES  # plan D7: null on SCHEDULED, NO_WINNER, CANCELLED, POSTPONED
REFUND_STATUSES: Final = frozenset({"CANCELLED", "POSTPONED"})  # as `DropResult.refundedSantim`'s
REFUNDED: Final = "REFUNDED"
ACTIVE: Final = "ACTIVE"


# ---------------------------------------------------------------- the cursor (plan D10)
@dataclass(frozen=True, slots=True)
class After:
    """Where the next page starts: after (rank, at, drop id) in the tab's order. `rank` is 0 in `finished`."""

    rank: int
    at: datetime  # active: the start; finished: the end
    drop_id: uuid.UUID


def encode_cursor(tab: Tab, after: After) -> str:
    fields: dict[str, Any] = {"t": _TAB_KEY[tab], "m": to_ms(after.at), "i": str(after.drop_id)}
    if tab == "active":
        fields["r"] = after.rank
    raw = json.dumps(fields, separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(raw.encode()).rstrip(b"=").decode("ascii")


def decode_cursor(tab: Tab, cursor: str) -> After:
    bad = ProblemError(
        ErrorCode.VALIDATION,
        422,
        "cursor is malformed or from the other tab",
        errors=[{"loc": ["query", "cursor"], "msg": "bad cursor", "type": "cursor"}],
    )
    if len(cursor) > CURSOR_MAX_LEN:
        raise bad
    keys = {"t", "m", "i", "r"} if tab == "active" else {"t", "m", "i"}
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if not isinstance(data, dict) or set(data) != keys or data["t"] != _TAB_KEY[tab]:
            raise ValueError("cursor fields")
        if type(data["m"]) is not int or not 0 <= data["m"] <= _CURSOR_MS_MAX:
            raise ValueError("cursor time out of range")
        rank = data.get("r", 0)
        if type(rank) is not int or rank not in (0, 1):
            raise ValueError("cursor rank")
        drop_id = uuid.UUID(str(data["i"]))
        if str(drop_id) != data["i"]:  # exactly the form `encode_cursor` writes
            raise ValueError("cursor id")
        return After(rank, from_ms(data["m"]), drop_id)
    except (ValueError, TypeError, KeyError, OverflowError, binascii.Error, UnicodeDecodeError):
        raise bad from None


# ---------------------------------------------------------------- the SQL (fixed statements: bandit B608)
# Each statement is `_ROWS` + a key + `_WHERE` + a tab's statuses, then its order. The SQL keywords stay in
# the plain constants, so the f-strings below only join them.
_ROWS: Final = (
    "SELECT * FROM (SELECT r.drop_id, r.bids_used, r.spent_santim, r.entry_fee_santim AS entry_paid_santim, "
    "r.status AS reg_status, d.code, d.status, d.start_at, d.postponed_from_start_at, d.deadline_at, "
    "d.fee_ladder_santim, "
    "d.entry_fee_santim AS drop_entry_fee_santim, d.leader_user_id, p.name AS p_name, "
    "p.images[1] AS p_image, p.image_small AS p_image_small, p.category AS p_category, "
    "p.reference_price_santim AS p_reference_price_santim, "
)
_WHERE: Final = (
    " FROM registrations r JOIN drops d ON d.id = r.drop_id JOIN products p ON p.id = d.product_id "
    "WHERE r.user_id = :u AND cardinality(p.images) > 0 AND "
)
_ACTIVE_KEY: Final = "CASE WHEN d.status = 'SCHEDULED' THEN 1 ELSE 0 END AS rank, d.start_at AS at"
_ACTIVE_IN: Final = "d.status IN ('SCHEDULED', 'LIVE', 'PAUSED')) m "
_ENDED_KEY: Final = (
    "0 AS rank, CASE d.status "
    "WHEN 'CANCELLED' THEN coalesce((SELECT min(a.at) FROM audit_log a WHERE a.entity = 'drop' "
    "AND a.entity_id = d.id AND a.action = 'drop.cancelled'), d.start_at) "
    "WHEN 'POSTPONED' THEN coalesce(d.funding_checked_at, d.start_at) "
    "ELSE coalesce(d.closed_at, d.start_at) END AS at"
)
_FINISHED_IN: Final = (
    "d.status IN ('POSTPONED', 'CLOSED', 'AWARDED', 'NO_WINNER', 'FULFILLED', 'FORFEITED', 'CANCELLED')) m "
)
_ACTIVE_ORDER: Final = "ORDER BY m.rank, m.at, m.drop_id LIMIT :limit"
_ACTIVE_AFTER: Final = "WHERE (m.rank, m.at, m.drop_id) > (:rank, :at, :id) "
_FINISHED_ORDER: Final = "ORDER BY m.at DESC, m.drop_id DESC LIMIT :limit"
_FINISHED_AFTER: Final = "WHERE (m.at, m.drop_id) < (:at, :id) "
_PAGE: Final = {
    ("active", False): text(f"{_ROWS}{_ACTIVE_KEY}{_WHERE}{_ACTIVE_IN}{_ACTIVE_ORDER}"),
    ("active", True): text(f"{_ROWS}{_ACTIVE_KEY}{_WHERE}{_ACTIVE_IN}{_ACTIVE_AFTER}{_ACTIVE_ORDER}"),
    ("finished", False): text(f"{_ROWS}{_ENDED_KEY}{_WHERE}{_FINISHED_IN}{_FINISHED_ORDER}"),
    ("finished", True): text(f"{_ROWS}{_ENDED_KEY}{_WHERE}{_FINISHED_IN}{_FINISHED_AFTER}{_FINISHED_ORDER}"),
}


async def _rows(conn: AsyncConnection, user_id: uuid.UUID, tab: Tab, after: After | None) -> list[Row[Any]]:
    params: dict[str, Any] = {"u": user_id, "limit": PAGE_SIZE + 1}
    if after is not None:
        params |= {"rank": after.rank, "at": after.at, "id": after.drop_id}
    return list((await conn.execute(_PAGE[(tab, after is not None)], params)).all())


# ---------------------------------------------------------------- a row (plan D4–D7, D9)
def _row(
    row: Row[Any], tab: Tab, user_id: uuid.UUID, handles: dict[uuid.UUID, str], claims: dict[uuid.UUID, str]
) -> MyDropRowOut:
    ladder = tuple(Santim(int(fee)) for fee in row.fee_ladder_santim)
    used, active = int(row.bids_used), row.reg_status == ACTIVE
    # what was paid (the registration's fee) and, refunded, what came back: the cancel (or the old funding
    # gate) refunds the entry and every balance bid fee in one transaction, the only path to REFUNDED
    # (`lifecycle` `_refund_drop`; its README says this read depends on it: ledger-money MINOR 3)
    gross_santim = gross_spend(int(row.entry_paid_santim), int(row.spent_santim))
    leader = row.leader_user_id if row.status in LEADER_SHOWN else None
    outcome = None
    if tab == "finished":
        refunded = row.reg_status == REFUNDED and row.status in REFUND_STATUSES  # ledger-money NIT 5
        outcome = MyDropOutcomeOut(
            won=row.drop_id in claims,
            refunded_santim=gross_santim if refunded else 0,
            claim_status=claims.get(row.drop_id),
        )
    return MyDropRowOut(
        drop_id=row.drop_id,
        code=row.code,
        status=row.status,
        postponed_from_start_at=row.postponed_from_start_at,  # B25 (0023): null unless an admin moved it
        start_at=row.start_at,
        deadline_at=row.deadline_at,
        product=MyDropProductOut(
            name=row.p_name,
            image=row.p_image,
            image_small=row.p_image_small,
            category=row.p_category,
            reference_price_santim=row.p_reference_price_santim,
        ),
        mine=MyDropMineOut(
            bids_used=used,
            max_bids=len(ladder),
            spent_santim=gross_santim,
            # the drop's entry fee, as DropDetail's (equal to the registration's for every paid row: 0003)
            max_spend_santim=max_spend(Santim(int(row.drop_entry_fee_santim)), ladder),
            is_leader=row.leader_user_id == user_id and row.status != "CANCELLED",  # as `my_state`
            next_fee_santim=next_fee(used, ladder) if tab == "active" and active else None,
        ),
        leader_handle=None if leader is None else handles.get(leader),
        outcome=outcome,
    )


def _after(row: Row[Any]) -> After:
    return After(int(row.rank), row.at, row.drop_id)


async def page(conn: AsyncConnection, user_id: uuid.UUID, tab: Tab, after: After | None) -> MyDropsOut:
    """One page of the caller's `tab` after `after` (`decode_cursor`, done before the snapshot is taken: a
    junk cursor costs no pool connection, security NIT 1), in the caller's snapshot."""
    rows = await _rows(conn, user_id, tab, after)
    more = len(rows) > PAGE_SIZE
    shown: Sequence[Row[Any]] = rows[:PAGE_SIZE]
    handles = await handles_of(conn, (r.leader_user_id for r in shown if r.status in LEADER_SHOWN))
    won = [r.drop_id for r in shown if r.status in WINNER_STATUSES]
    claims = await claim_statuses(conn, user_id, won) if tab == "finished" else {}
    return MyDropsOut(
        items=[_row(r, tab, user_id, handles, claims) for r in shown],
        next_cursor=encode_cursor(tab, _after(shown[-1])) if more else None,
    )
