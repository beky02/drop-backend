"""Tickets without a session (B21a): a value stored before the deploy by the old spectator path redeems as
no ticket through `RedisTickets.redeem` (the gateway then closes 4401: `test_gateway_ws.py`), and nothing of
it is logged."""

from __future__ import annotations

import logging
import uuid
from typing import Any, cast

import pytest
from redis.asyncio import Redis

from app.modules.live.tickets import RedisTickets, TicketClaims, ticket_key

TICKET = "A" * 43  # well-formed (base64url of 32 bytes)


class _FakeRedis:
    def __init__(self, stored: dict[str, bytes]) -> None:
        self.stored = stored

    async def getdel(self, key: str) -> bytes | None:
        return self.stored.pop(key, None)


def _store(value: bytes) -> RedisTickets:
    fake: Any = _FakeRedis({ticket_key(TICKET): value})
    return RedisTickets(cast(Redis, fake), timeout_s=1.0)


async def test_a_stored_spectator_ticket_redeems_as_none(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    store = _store(b'{"u":null,"s":null}')
    assert await store.redeem(TICKET) is None
    assert await store.redeem(TICKET) is None  # and once only, as any ticket
    assert TICKET not in caplog.text


@pytest.mark.parametrize(
    "value",
    [b'{"u":null,"s":"0190f0a0-0000-7000-8000-0000000000a1"}', b'{"u":"x","s":null}', b"[]", b"not json"],
)
async def test_half_or_broken_tickets_redeem_as_none(value: bytes) -> None:
    assert await _store(value).redeem(TICKET) is None


async def test_a_session_ticket_redeems_to_its_claims() -> None:
    user, session = uuid.uuid4(), uuid.uuid4()
    store = _store(f'{{"u":"{user}","s":"{session}"}}'.encode())
    assert await store.redeem(TICKET) == TicketClaims(user, session)
