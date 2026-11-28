"""B09c criterion 4: the hot path gains no round trip. An accepted bid's statements, counted at the driver."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from sqlalchemy import event

from app.modules.bids.service import BidCommand, Ceiling, place_bid
from app.shared.db import db_now_ms, tx
from app.shared.idempotency import request_hash
from tests._bidders import live_drop, register
from tests._payments import PayRig

pytestmark = pytest.mark.slow  # a database test (B13b Follow-ups 2: `make check` needs no Docker)

# Counted on `main` at a071179 (before B09c): pre-checks (handle, tokens) plus the locked transaction: 14.
# B18a drops the token count before the lock (paid bids only): 13. The previous leader's `you` (after the
# response) is left out. B21c: the decision ceiling's `statement_timeout` rides on the transaction's first
# statement (the replay lookup), so still 13.
ACCEPTED_BID_STATEMENTS = 13


def _cmd(user: uuid.UUID, drop: uuid.UUID) -> BidCommand:
    body = {"expectedBidNumber": 1, "useFreeToken": False}
    return BidCommand(
        user_id=user,
        drop_id=drop,
        key=str(uuid.uuid4()),
        expected_bid_number=1,
        use_free_token=False,
        request_hash=request_hash("POST", f"/drops/{drop}/bids", body),
    )


async def test_accepted_bid_statement_count(pay: PayRig) -> None:
    users = [(await pay.user(n))[1] for n in range(2)]
    drop = uuid.UUID(str(await live_drop(pay.engine)))
    async with tx(pay.engine) as conn:
        now = await db_now_ms(conn)
        for user in users:
            await register(conn, drop, user, 0, now)
    for user in users:
        await pay.fund(user, 50_000)
    later: list[Callable[[], Awaitable[None]]] = []
    first = await place_bid(
        pay.engine, _cmd(users[0], drop), defer=later.append, may_retry=None, ceiling=None
    )  # warms the flag cache
    assert first.status_code == 201, first.body

    statements: list[str] = []

    def count(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    sync_engine = pay.engine.sync_engine
    event.listen(sync_engine, "before_cursor_execute", count)
    try:
        second = await place_bid(
            pay.engine,
            _cmd(users[1], drop),
            defer=later.append,
            may_retry=None,
            ceiling=Ceiling.after_ms(30_000),  # B21c: the bounded path, never reached
        )
    finally:
        event.remove(sync_engine, "before_cursor_execute", count)
    assert second.status_code == 201, second.body
    assert len(statements) == ACCEPTED_BID_STATEMENTS, statements
    timed = [s for s in statements if "set_config('statement_timeout'" in s]
    assert len(timed) == 1 and "FROM (SELECT 1) AS one LEFT JOIN bid_attempts" in timed[0], statements
