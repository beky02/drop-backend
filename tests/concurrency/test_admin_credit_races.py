"""B16a (plan §2 criterion 4): the admin test credit twice at once, with the overlap forced (ledger-money
MINOR 2): a holder connection takes the lock both requests need, both are seen waiting in `pg_locks`, then the
holder lets go, as B16c's `test_signup_races.py` does.

- The same Idempotency-Key twice: the holder takes the admin key's advisory lock (as a first request with the
  key, still running). Since B21e (`idempotency.lock_key_nowait`) neither waits: both answer 503 at once with
  nothing booked; once the holder lets go, the retry books and stores, the next one replays: one entry.
- Two keys whose credits together pass the cap, on an account with no wallet yet: the holder inserts the
  wallet row (uncommitted). Both requests' `create_wallet` waits on it; then the wallet's `FOR UPDATE`
  serialises them: one 200, one 409 `BALANCE_CAP`, never a balance over the cap.
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.money import BALANCE_CAP_SANTIM
from app.shared.idempotency import IDEMPOTENCY_LOCK_NS, KEY_IN_PROGRESS
from tests._api import ApiRig
from tools.admin_token import DEV_ADMIN_ID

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


async def _rows(api: ApiRig, sql: str) -> int:
    async with api.engine.connect() as conn:
        return int((await conn.execute(text(sql))).scalar_one())


async def _waiters(engine: AsyncEngine, locktype: str) -> int:
    async with engine.connect() as probe:
        sql = text("SELECT count(*) FROM pg_locks WHERE NOT granted AND locktype = :t")
        return int((await probe.execute(sql, {"t": locktype})).scalar_one())


async def _until_waiting(engine: AsyncEngine, count: int, locktype: str) -> None:
    for _ in range(100):  # the requests' lock waits are bounded on the server side (the 2 s lock_timeout)
        if await _waiters(engine, locktype) >= count:
            return
        await asyncio.sleep(0.01)
    pytest.fail(f"the requests never both waited on the holder's {locktype} lock")


async def test_same_key_twice_at_once_is_503_at_once_then_books_once(api: ApiRig) -> None:
    user_id, key = await api.user_id(await api.consented_session()), uuid.uuid4()
    async with api.engine.connect() as holder:
        held = await holder.begin()
        await holder.execute(
            text("SELECT pg_advisory_xact_lock(:ns, hashtext(:k))"),
            {"ns": IDEMPOTENCY_LOCK_NS, "k": f"admin:{DEV_ADMIN_ID}:{str(key).lower()}"},
        )
        both = await asyncio.gather(*(_credit(api, user_id, 5000, key) for _ in range(2)))
        assert await _waiters(api.engine, "advisory") == 0  # neither waited for the key
        assert [(r.status_code, r.json()["detail"]) for r in both] == [(503, KEY_IN_PROGRESS)] * 2
        assert all(r.headers["retry-after"] == "1" for r in both)
        assert await _entries(api, user_id) == []  # nothing booked while the key was held
        await held.commit()
    first = await _credit(api, user_id, 5000, key)
    second = await _credit(api, user_id, 5000, key)
    assert (first.status_code, second.status_code) == (200, 200), (first.text, second.text)
    assert first.json() == second.json()
    assert await _entries(api, user_id) == [5000]
    assert await _rows(api, "SELECT count(*) FROM admin_idempotency_keys") == 1
    assert await _rows(api, "SELECT count(*) FROM audit_log WHERE action = 'user.test_credited'") == 1


async def test_two_credits_past_the_cap_one_wins(api: ApiRig) -> None:
    user_id = await api.user_id(await api.consented_session())  # a telebirr login: no wallet yet
    amount = BALANCE_CAP_SANTIM // 2 + 100  # either fits alone, both together pass the cap
    async with api.engine.connect() as holder:
        held = await holder.begin()
        await holder.execute(text("INSERT INTO wallets (user_id) VALUES (:u)"), {"u": user_id})
        both = [asyncio.create_task(_credit(api, user_id, amount, uuid.uuid4())) for _ in range(2)]
        await _until_waiting(api.engine, 2, "transactionid")
        await held.commit()
    answers = await asyncio.gather(*both)
    assert sorted(r.status_code for r in answers) == [200, 409], [r.text for r in answers]
    assert [r.json()["code"] for r in answers if r.status_code == 409] == ["BALANCE_CAP"]
    assert await _entries(api, user_id) == [amount]
    assert await _rows(api, "SELECT count(*) FROM admin_idempotency_keys") == 1  # the loser stored nothing
    assert await _rows(api, "SELECT count(*) FROM audit_log WHERE action = 'user.test_credited'") == 1
