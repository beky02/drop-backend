"""B09d (S2-12): no payload marker reaches the Postgres log, and `drop_readonly` reads no digest or claim."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.shared.db import create_engine
from tests._db import postgres_log
from tests._payments import PayRig

pytestmark = pytest.mark.slow
XFAIL = pytest.mark.xfail(strict=True, reason="B09d: fixed by the next commits")


def _marker() -> str:
    return f"MARK{uuid.uuid4().hex[:12].upper()}"


@XFAIL
async def test_trade_number_race_leaves_nothing_in_the_postgres_log(pay: PayRig) -> None:
    """K-10's race (six orders, one trade number, at once), with a trade number no log may hold."""
    trade = _marker()
    bodies = []
    for n in range(6):
        session, _ = await pay.user(n)
        bodies.append(pay.signed(await pay.payment_fields(await pay.order(session), tradeNo=trade)))
    for _ in range(3):  # a race needs company: three rounds
        answers = await asyncio.gather(*(pay.hook(body) for body in bodies))
        assert [a.status_code for a in answers] == [200] * 6
    assert await pay.count("SELECT count(*) FROM ledger_entries WHERE type = 'TOPUP_CREDIT'") == 1
    assert trade not in postgres_log()


async def test_webhook_cases_leave_no_payload_in_the_postgres_log(pay: PayRig) -> None:
    marks = [_marker() for _ in range(5)]
    session, _ = await pay.user()
    paid = await pay.order(session)
    assert (await pay.hook(pay.signed(await pay.payment_fields(paid, tradeNo=marks[0])))).status_code == 200
    cases = [
        await pay.payment_fields(paid, tradeNo=marks[1]),  # contradicts the PAID order
        await pay.payment_fields(await pay.order(session), amount="49.00", tradeNo=marks[2]),  # mismatch
        await pay.payment_fields(uuid.uuid4(), tradeNo=marks[3]),  # unknown order
        await pay.payment_fields(await pay.order(session), status=marks[4]),  # malformed
    ]
    for fields in cases:
        await pay.hook(pay.signed(fields))
    log = postgres_log()
    assert [m for m in marks if m in log] == []


@pytest.mark.parametrize(
    "query",
    [
        "SELECT digest FROM webhook_messages",
        "SELECT body_sha256 FROM payment_events",
        "SELECT * FROM idempotency_claims",
        "SELECT request_hash FROM idempotency_claims",
    ],
)
@XFAIL
async def test_readonly_cannot_read_digests_or_claims(pay: PayRig, query: str) -> None:
    session, _ = await pay.user()
    await pay.pay(await pay.order(session))
    engine = create_engine(pay.urls.readonly, pool_size=1, max_overflow=0)
    try:
        with pytest.raises(DBAPIError, match="permission denied"):
            async with engine.connect() as conn:
                await conn.execute(text(query))
    finally:
        await engine.dispose()
