"""B09b criterion 6: a lost notify is credited within 300 s, with real processes over sockets.

The API (uvicorn), the worker (arq, its own cron) and the telebirr mock (uvicorn) run as subprocesses against
the Testcontainers Postgres and Redis, and talk over TCP. telebirr answers every query 300 ms late.

**No head start** (B09 review-2 §2): the target is the one order of its user, in the same group as the backlog
(30 minutes old: past payable, on the slow gap), due no earlier than any backlog order. 25 users have 40 due
orders each. The target is paid (its notify lost) right after the worker was told "pending", the worst moment,
and its next query answers 503.

About 5 minutes, so it is not in `make verify`: `make smoke-reconcile` runs it.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.shared.db import create_engine, tx
from tests._api import CONSENT_VERSION
from tests._db import DbUrls, insert_user, set_test_flags
from tests._engine import wait_until
from tests._keys import KeySet
from tests._processes import DEV, processes

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        os.environ.get("DROP_SMOKE") != "1", reason="real processes, ~5 min: make smoke-reconcile"
    ),
]

BACKLOG = (
    "INSERT INTO topup_orders (id, user_id, amount_santim, status, created_at, next_check_at) "
    "SELECT gen_random_uuid(), (CAST(:users AS uuid[]))[1 + n % cardinality(CAST(:users AS uuid[]))], 100, "
    "'PENDING', clock_timestamp() - interval '30 minutes', clock_timestamp() - interval '10 seconds' "
    "FROM generate_series(1, 1000) AS n"
)


async def _sql(urls: DbUrls, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(urls.admin)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


async def test_lost_notify_credited_within_300_s_with_a_503_and_a_backlog(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, tmp_path: Path
) -> None:
    await set_test_flags(clean_db, TOPUP_ENABLED=True, PAID_BIDDING_ENABLED=True)
    with processes(clean_db, telebirr_keys, redis_url, tmp_path / "logs") as (api, mock):
        async with (
            httpx.AsyncClient(base_url=api, timeout=10) as client,
            httpx.AsyncClient(base_url=mock, timeout=10, headers=DEV) as telebirr,
        ):

            async def up() -> bool:
                try:
                    return (await client.get("/healthz")).status_code == 200 and (
                        await telebirr.get("/healthz")
                    ).status_code == 200
                except httpx.TransportError:
                    return False

            await wait_until(up, within=30, interval=0.2, what="the API and the mock")
            assert (await telebirr.post("/simulate/query-latency", params={"ms": 300})).status_code == 200

            login = await client.post("/v1/auth/telebirr", json={"authCode": "test-251912345642"})
            assert login.status_code == 200, login.text
            auth = {"Authorization": f"Bearer {login.json()['accessToken']}"}
            consent = await client.post(
                "/v1/me/consent",
                json={"version": CONSENT_VERSION, "isAdult": True},
                headers={**auth, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert consent.status_code == 204, consent.text
            created = await client.post(
                "/v1/wallet/topups",
                json={"amountSantim": 5000},
                headers={**auth, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert created.status_code == 201, created.text
            order = created.json()["id"]

            app_engine = create_engine(clean_db.app, pool_size=1, max_overflow=0)
            try:
                async with tx(app_engine) as conn:
                    users = [await insert_user(conn) for _ in range(25)]
            finally:
                await app_engine.dispose()
            await _sql(clean_db, BACKLOG, users=users)
            # the target: as old as the backlog, due no earlier than any of it, its user's only order
            await _sql(
                clean_db,
                "UPDATE topup_orders SET created_at = created_at - interval '30 minutes', "
                "next_check_at = clock_timestamp() WHERE id = :id",
                id=order,
            )

            async def stored() -> Any:
                (row,) = await _sql(
                    clean_db,
                    "SELECT status, credit_outcome, next_check_at, check_lease_until, check_count, "
                    "clock_timestamp() AS now FROM topup_orders WHERE id = :id",
                    id=order,
                )
                return row

            async def answered_pending() -> bool:  # asked, and scheduled again from its answer
                row = await stored()
                return row.check_count >= 1 and row.check_lease_until is None and row.next_check_at > row.now

            await wait_until(
                answered_pending, within=150, interval=0.1, what="the worker to ask about the order"
            )
            assert (
                await telebirr.post(f"/simulate/query-fault/{order}", params={"count": 1})
            ).status_code == 200
            paid = await telebirr.post(f"/simulate/pay/{order}", params={"deliver": "false"})
            assert paid.status_code == 200, paid.text
            paid_at, asked_before = (await stored()).now, (await stored()).check_count

            async def credited() -> bool:
                row = await stored()
                return (row.status, row.credit_outcome) == ("PAID", "CREDITED")

            await wait_until(credited, within=330, interval=0.5, what="the credit")
            row = await stored()
            took = (row.now - paid_at).total_seconds()
            asked = row.check_count - asked_before
            print(f"B09b c6: paid → credited in {took:.1f} s, asked {asked} times since")  # noqa: T201
            assert took <= 300
            assert asked >= 2  # the 503, then the answer
            wallet = await client.get("/v1/wallet", headers=auth)
            assert wallet.json()["balanceSantim"] == 5000
            backlog_asked = await _sql(
                clean_db, "SELECT count(*) FROM topup_orders WHERE check_count > 0 AND id <> :id", id=order
            )
            assert backlog_asked[0][0] == 1000  # the backlog was there, and asked
    print("B09b c6: logs in", tmp_path / "logs")  # noqa: T201
