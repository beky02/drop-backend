"""Support cases (B11, PRD S8 "Report a problem with this drop", TDD §7.1; plan §2.4, D10, D11).

A user files a case with their own bid receipt ids. Every id must be one of the caller's bids: an unknown id
and someone else's get the same 422, so nobody can probe another user's receipts. The case is the record (no
audit row: the message may hold personal data, and an audit row is permanent and hash-chained).
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import from_ms, to_ms
from app.core.hashchain import iso_ms
from app.modules.support import repo
from app.modules.support.schemas import SupportCaseIn
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ids import uuid7

ADMIN_PAGE: Final = 100
CURSOR_MAX_LEN: Final = 200
_CURSOR_MS_MAX: Final = 4_102_444_800_000  # 2100-01-01


def _invalid(field: str, msg: str) -> ProblemError:
    return ProblemError(
        ErrorCode.VALIDATION, 422, msg, errors=[{"loc": ["body", field], "msg": msg, "type": "support_case"}]
    )


async def create_case(conn: AsyncConnection, user_id: uuid.UUID, body: SupportCaseIn) -> dict[str, Any]:
    """Check the drop and the receipts, store the case. Returns the 201 body (`caseId`, `createdAt`)."""
    if body.drop_id is not None and not await repo.is_public_drop(conn, body.drop_id):
        raise _invalid("dropId", "no such drop")
    bids = list(body.bid_ids or [])
    if bids:
        found = await repo.own_bids(conn, user_id, bids)
        if len(found) != len(bids):
            raise _invalid("bidIds", "every bid id must be the receipt of one of your own bids")
        if body.drop_id is not None and any(r.drop_id != body.drop_id for r in found):
            raise _invalid("bidIds", "the bids must be in the drop you named")
    case_id = uuid7()
    created = await repo.insert(conn, case_id, user_id, body.category, body.drop_id, bids, body.message)
    return {"caseId": str(case_id), "createdAt": iso_ms(created)}


# ------------------------------------------------------------------ the admin list (D11)
def _encode(created_at: datetime, case_id: uuid.UUID) -> str:
    raw = json.dumps({"t": to_ms(created_at), "i": str(case_id)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).rstrip(b"=").decode("ascii")


def _decode(cursor: str) -> tuple[datetime, uuid.UUID]:
    bad = ProblemError(
        ErrorCode.VALIDATION,
        422,
        "cursor is malformed",
        errors=[{"loc": ["query", "cursor"], "msg": "bad cursor", "type": "cursor"}],
    )
    if len(cursor) > CURSOR_MAX_LEN:
        raise bad
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if (
            not isinstance(data, dict)
            or type(data.get("t")) is not int
            or not 0 <= data["t"] <= _CURSOR_MS_MAX
        ):
            raise ValueError("cursor fields")
        return from_ms(data["t"]), uuid.UUID(str(data["i"]))
    except (ValueError, TypeError, KeyError, OverflowError, binascii.Error, UnicodeDecodeError):
        raise bad from None


async def admin_page(conn: AsyncConnection, cursor: str | None) -> dict[str, Any]:
    """`{items: AdminSupportCase[], nextCursor}`: newest first, 100 a page."""
    rows = await repo.page(conn, None if cursor is None else _decode(cursor), ADMIN_PAGE + 1)
    items = [
        {
            "caseId": str(r.id),
            "userId": str(r.user_id),
            "handle": r.handle,
            "category": r.category,
            "dropId": None if r.drop_id is None else str(r.drop_id),
            "bidIds": [str(b) for b in r.bid_ids],
            "message": r.message,
            "status": r.status,
            "createdAt": iso_ms(r.created_at),
        }
        for r in rows[:ADMIN_PAGE]
    ]
    last = rows[ADMIN_PAGE - 1] if len(rows) > ADMIN_PAGE else None
    return {"items": items, "nextCursor": None if last is None else _encode(last.created_at, last.id)}
