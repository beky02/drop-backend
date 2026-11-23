"""B09d (S2-13): the app role can't rewind a webhook message's dedupe state."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.shared.db import tx
from tests._payments import PayRig

pytestmark = pytest.mark.slow

REWINDS = {
    "parsed_swapped": "UPDATE webhook_messages SET parsed_event_id = (SELECT id FROM payment_events "
    "ORDER BY received_at DESC LIMIT 1)",
    "copies_down": "UPDATE webhook_messages SET copies = 1",
    "processed_cleared": "UPDATE webhook_messages SET processed_at = NULL",
    "processed_moved": "UPDATE webhook_messages SET processed_at = processed_at - interval '1 day'",
    "first_event_swapped": "UPDATE webhook_messages SET first_event_id = (SELECT id FROM payment_events "
    "ORDER BY received_at DESC LIMIT 1)",
    "digest_changed": "UPDATE webhook_messages SET digest = sha256(digest)",
    "route_changed": "UPDATE webhook_messages SET route = 'refund'",
    "created_moved": "UPDATE webhook_messages SET created_at = created_at - interval '1 day'",
    "deleted": "DELETE FROM webhook_messages",
    "truncated": "TRUNCATE webhook_messages",
}


async def _processed_message(pay: PayRig) -> None:
    session, _ = await pay.user()
    body = await pay.pay_notify(await pay.order(session))
    for _ in range(3):
        assert (await pay.hook(body)).status_code == 200
    other = pay.signed(await pay.payment_fields(await pay.order(session)))
    assert (await pay.hook(other)).status_code == 200  # a second event to swap in


@pytest.mark.parametrize("change", list(REWINDS))
async def test_app_role_cannot_rewind(pay: PayRig, change: str) -> None:
    await _processed_message(pay)
    before = await pay.rows("SELECT * FROM webhook_messages ORDER BY created_at")
    with pytest.raises(DBAPIError):
        async with tx(pay.engine) as conn:
            await conn.execute(text(REWINDS[change]))
    assert await pay.rows("SELECT * FROM webhook_messages ORDER BY created_at") == before


async def test_forward_moves_are_allowed(pay: PayRig) -> None:
    session, _ = await pay.user()
    body = await pay.pay_notify(await pay.order(session))
    assert (await pay.hook(body)).status_code == 200
    async with tx(pay.engine) as conn:
        await conn.execute(text("UPDATE webhook_messages SET copies = copies + 1"))
        await conn.execute(
            text("UPDATE webhook_messages SET refused_at = clock_timestamp()")
        )  # NULL → a time
        await conn.execute(
            text("UPDATE webhook_messages SET processed_at = processed_at")
        )  # no change is fine
    assert await pay.count("SELECT copies FROM webhook_messages") == 2
    with pytest.raises(DBAPIError):  # and never again
        async with tx(pay.engine) as conn:
            await conn.execute(text("UPDATE webhook_messages SET refused_at = clock_timestamp()"))
