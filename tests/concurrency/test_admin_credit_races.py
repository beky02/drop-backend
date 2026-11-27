"""B16a (plan §2 criterion 4): the admin test credit at once, twice. The outcomes don't depend on the order
the two requests reach the locks, so nothing is timed or forced (B13a):

- The same Idempotency-Key twice at once: the admin key's lock (`lock_key`) serialises them, the second
  replays the first's stored answer, and one entry is booked.
- Two keys whose credits together pass the cap, on an account with no wallet yet: the wallet's insert and its
  `FOR UPDATE` serialise them, so one is 200 and the other 409 `BALANCE_CAP`, never a balance over the cap.
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import text

from app.core.money import BALANCE_CAP_SANTIM
from tests._api import ApiRig

pytestmark = pytest.mark.slow

WHY = "demo account for the pilot"


async def _credit(api: ApiRig, user_id: uuid.UUID, amount: int, key: uuid.UUID) -> httpx.Response:
    return await api.client.post(
        f"/v1/admin/users/{user_id}/test-credit",
        json={"amountSantim": amount, "reason": WHY},
        headers=api.admin_headers("OPS", key=key),
    )


async def _entries(api: ApiRig, user_id: uuid.UUID) -> list[int]:
    async with api.engine.connect() as conn:
        sql = text(
            "SELECT balance_after_santim FROM ledger_entries WHERE user_id = :u ORDER BY wallet_version"
        )
        return [int(v) for v in (await conn.execute(sql, {"u": user_id})).scalars()]


async def test_same_key_twice_at_once_books_once(api: ApiRig) -> None:
    user_id, key = await api.user_id(await api.consented_session()), uuid.uuid4()
    first, second = await asyncio.gather(_credit(api, user_id, 5000, key), _credit(api, user_id, 5000, key))
    assert (first.status_code, second.status_code) == (200, 200), (first.text, second.text)
    assert first.json() == second.json()
    assert await _entries(api, user_id) == [5000]


async def test_two_credits_past_the_cap_one_wins(api: ApiRig) -> None:
    user_id = await api.user_id(await api.consented_session())
    amount = BALANCE_CAP_SANTIM // 2 + 100  # either fits alone, both together pass the cap
    answers = await asyncio.gather(
        _credit(api, user_id, amount, uuid.uuid4()), _credit(api, user_id, amount, uuid.uuid4())
    )
    assert sorted(r.status_code for r in answers) == [200, 409], [r.text for r in answers]
    assert [r.json()["code"] for r in answers if r.status_code == 409] == ["BALANCE_CAP"]
    assert await _entries(api, user_id) == [amount]
