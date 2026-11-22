"""B09 helpers: the real API, the real mock telebirr and the real worker jobs, wired in-process (no sockets).

- `PayRig.pay` makes the mock take the money and then hands its signed notify to our webhook, byte for byte.
- Worker jobs run as the functions arq would call (`app.entrypoints.worker`), with the same ctx.
- Time is moved on the DB clock by backdating rows as the superuser: creation times are immutable for the app
  role (0002 trigger), and no code under test reads another clock.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.adapters.telebirr.signing import sign_fields
from app.core.money import Santim
from app.entrypoints.worker import process_refunds, reconcile_settlement, reconcile_topups
from app.modules.invariants.interface import check_all
from app.modules.wallet.interface import LedgerType, RefType, credit
from app.shared.db import create_engine, db_now_ms, snapshot, tx
from tests._api import ApiRig, start_api, stop_api
from tests._db import DbUrls, set_test_flags
from tests._keys import APP_ID, KeySet

PAYMENT_HOOK = "/v1/webhooks/telebirr/payment"
REFUND_HOOK = "/v1/webhooks/telebirr/refund"


@dataclass
class PayRig:
    api: ApiRig
    urls: DbUrls
    keys: KeySet
    expect_violations: bool = False  # set by a test that breaks the books on purpose

    @property
    def engine(self) -> AsyncEngine:
        return self.api.engine

    @property
    def mock(self) -> Any:
        """The mock telebirr's state."""
        return self.api.telebirr.server.state.mock

    # ------------------------------------------------------------ users and wallets
    async def user(self, n: int = 0) -> tuple[dict[str, Any], uuid.UUID]:
        session = await self.api.consented_session(f"2519{12000000 + n:08d}")
        return session, await self.api.user_id(session)

    async def fund(self, user_id: uuid.UUID, amount: int) -> None:
        """Money with no top-up behind it (never refundable to telebirr)."""
        async with tx(self.engine) as conn:
            ref = uuid.uuid4()
            await credit(
                conn, user_id, Santim(amount), LedgerType.TEST_CREDIT, RefType.TEST, ref, f"fund:{ref}"
            )

    async def restrict(self, user_id: uuid.UUID, column: str) -> None:
        """A break (`break_until`) or an exclusion (`excluded_until`: set by staff only) for a day."""
        sql = {
            "break_until": "INSERT INTO user_limits (user_id, break_until) "
            "VALUES (:u, clock_timestamp() + interval '1 day')",
            "excluded_until": "INSERT INTO user_limits (user_id, excluded_until) "
            "VALUES (:u, clock_timestamp() + interval '1 day')",
        }[column]
        async with tx(self.engine) as conn:
            await conn.execute(text(sql), {"u": user_id})

    async def balance(self, user_id: uuid.UUID) -> int:
        row = await self.one("SELECT balance_santim FROM wallets WHERE user_id = :u", u=user_id)
        return 0 if row is None else int(row.balance_santim)

    # ------------------------------------------------------------ user calls
    async def topup(
        self, session: dict[str, Any], amount: object = 5000, key: uuid.UUID | None = None
    ) -> httpx.Response:
        return await self.api.client.post(
            "/v1/wallet/topups",
            json={"amountSantim": amount},
            headers=self.api.write_headers(session, key),
        )

    async def order(self, session: dict[str, Any], amount: int = 5000) -> uuid.UUID:
        resp = await self.topup(session, amount)
        assert resp.status_code == 201, resp.text
        return uuid.UUID(resp.json()["id"])

    async def poll(self, session: dict[str, Any], order_id: object) -> httpx.Response:
        return await self.api.client.get(f"/v1/wallet/topups/{order_id}", headers=self.api.bearer(session))

    async def give_back(
        self, session: dict[str, Any], amount: object, key: uuid.UUID | None = None
    ) -> httpx.Response:
        return await self.api.client.post(
            "/v1/wallet/returns",
            json={"amountSantim": amount},
            headers=self.api.write_headers(session, key),
        )

    async def returned(self, session: dict[str, Any], amount: int) -> uuid.UUID:
        resp = await self.give_back(session, amount)
        assert resp.status_code == 202, resp.text
        return uuid.UUID(resp.json()["returnId"])

    async def follow(self, session: dict[str, Any], return_id: object) -> dict[str, Any]:
        resp = await self.api.client.get(f"/v1/wallet/returns/{return_id}", headers=self.api.bearer(session))
        assert resp.status_code == 200, resp.text
        body: dict[str, Any] = resp.json()
        return body

    async def wallet(self, session: dict[str, Any]) -> dict[str, Any]:
        resp = await self.api.client.get("/v1/wallet", headers=self.api.bearer(session))
        assert resp.status_code == 200, resp.text
        body: dict[str, Any] = resp.json()
        return body

    # ------------------------------------------------------------ telebirr's side
    async def simulate(self, path: str) -> dict[str, Any]:
        async with self.api.telebirr.server_client() as client:
            resp = await client.post(path)
        assert resp.status_code == 200, resp.text
        body: dict[str, Any] = resp.json()
        return body

    async def pay_notify(self, order_id: uuid.UUID, outcome: str = "success") -> bytes:
        """The user pays (or fails to); returns telebirr's signed notify without delivering it to us."""
        await self.simulate(f"/simulate/pay/{order_id}?outcome={outcome}")
        return self.api.telebirr.sink.raw[-1]

    async def lose_notify(self, order_id: uuid.UUID, outcome: str = "success") -> None:
        await self.simulate(f"/simulate/pay/{order_id}?outcome={outcome}&deliver=false")

    async def hook(self, body: bytes, path: str = PAYMENT_HOOK) -> httpx.Response:
        return await self.api.client.post(path, content=body, headers={"content-type": "application/json"})

    async def pay(self, order_id: uuid.UUID, outcome: str = "success") -> httpx.Response:
        return await self.hook(await self.pay_notify(order_id, outcome))

    async def credited(self, session: dict[str, Any], *amounts: int) -> list[uuid.UUID]:
        """Top-ups paid and credited, oldest first."""
        orders = []
        for amount in amounts:
            order_id = await self.order(session, amount)
            paid = await self.pay(order_id)
            assert paid.status_code == 200, paid.text
            orders.append(order_id)
        return orders

    def signed(self, fields: Mapping[str, str], *, key: str = "telebirr") -> bytes:
        private = self.keys.telebirr_private() if key == "telebirr" else self.keys.merchant_private()
        return json.dumps(sign_fields(private, fields)).encode()

    async def payment_fields(self, order_id: object, amount: str = "50.00", **over: str) -> dict[str, str]:
        async with self.engine.connect() as conn:
            now = await db_now_ms(conn)
        return {
            "notifyType": "PAYMENT",
            "appId": APP_ID,
            "merchOrderId": str(order_id),
            "status": "PAID",
            "amount": amount,
            "notifyTime": now.isoformat(),
            **over,
        }

    async def refund_fields(self, refund: Any, status: str = "SUCCEEDED", **over: str) -> dict[str, str]:
        async with self.engine.connect() as conn:
            now = await db_now_ms(conn)
        amount = int(refund.amount_santim)
        return {
            "notifyType": "REFUND",
            "appId": APP_ID,
            "merchOrderId": str(refund.order_id),
            "refundRequestNo": str(refund.id),
            "status": status,
            "amount": f"{amount // 100}.{amount % 100:02d}",
            "notifyTime": now.isoformat(),
            **over,
        }

    # ------------------------------------------------------------ the worker
    def worker_ctx(self, telebirr: object | None = None) -> dict[Any, Any]:
        return {
            "payments_engine": self.engine,
            "telebirr": telebirr or self.api.telebirr.adapter,
            "refund_notify_url": self.api.settings.telebirr_refund_notify_url,
            "telebirr_timeout_ms": int(self.api.settings.telebirr_timeout_s * 1000),
            "reconcile_concurrency": self.api.settings.reconcile_concurrency,
        }

    async def reconcile(self) -> int:
        return await reconcile_topups(self.worker_ctx())

    async def send_refunds(self) -> int:
        return await process_refunds(self.worker_ctx())

    async def settle(self) -> bool:
        return await reconcile_settlement(self.worker_ctx())

    # ------------------------------------------------------------ the DB
    async def rows(self, sql: str, **params: object) -> list[Any]:
        async with self.engine.connect() as conn:
            return list((await conn.execute(text(sql), params)).all())

    async def one(self, sql: str, **params: object) -> Any:
        found = await self.rows(sql, **params)
        assert len(found) <= 1
        return found[0] if found else None

    async def count(self, sql: str, **params: object) -> int:
        return int((await self.rows(sql, **params))[0][0])

    async def stored_order(self, order_id: object) -> Any:
        return await self.one("SELECT * FROM topup_orders WHERE id = :id", id=order_id)

    async def refunds(self) -> list[Any]:
        """Every refund, biggest first (in the tests that use two, the newer order's is the bigger)."""
        return await self.rows("SELECT * FROM return_refunds ORDER BY amount_santim DESC, id")

    async def cases(self) -> set[str]:
        return {r.kind for r in await self.rows("SELECT kind FROM finance_cases")}

    async def ledger(self, user_id: uuid.UUID) -> list[tuple[str, int]]:
        sql = "SELECT type, amount_santim FROM ledger_entries WHERE user_id = :u ORDER BY wallet_version"
        return [(r.type, int(r.amount_santim)) for r in await self.rows(sql, u=user_id)]

    async def as_superuser(self, sql: str, **params: object) -> None:
        engine = create_async_engine(self.urls.admin)
        try:
            async with engine.begin() as conn:
                await conn.execute(text("SET LOCAL session_replication_role = replica"))
                await conn.execute(text(sql), params)
        finally:
            await engine.dispose()

    async def age_order(self, order_id: object, seconds: int) -> None:
        """As if the order had been created (and its next check set) `seconds` ago."""
        await self.as_superuser(
            "UPDATE topup_orders SET created_at = created_at - make_interval(secs => :s), "
            "next_check_at = next_check_at - make_interval(secs => :s) WHERE id = :id",
            s=seconds,
            id=order_id,
        )

    async def refunds_due(self) -> None:
        """As if every refund's backoff had passed."""
        async with tx(self.engine) as conn:
            await conn.execute(
                text(
                    "UPDATE return_refunds SET next_attempt_at = clock_timestamp() - interval '1 second' "
                    "WHERE status IN ('QUEUED', 'SENT')"
                )
            )

    async def violations(self) -> list[str]:
        engine = create_engine(self.urls.readonly, pool_size=1, max_overflow=0)
        try:
            async with snapshot(engine) as conn:
                return sorted(v.kind for v in await check_all(conn) if v.severity == "error")
        finally:
            await engine.dispose()


@asynccontextmanager
async def pay_rig(urls: DbUrls, keys: KeySet, redis_url: str, **overrides: Any) -> AsyncIterator[PayRig]:
    await set_test_flags(urls, TOPUP_ENABLED=True, PAID_BIDDING_ENABLED=True)
    engine = create_engine(urls.app, pool_size=30, max_overflow=0)
    settings: dict[str, Any] = {
        "rate_limit_topups_count": 1000,
        "rate_limit_returns_count": 1000,
        # many orders per user: their limits are tested with their own rigs
        "topup_new_orders_window_max": 10_000,
        "topup_new_orders_day_max": 10_000,
        "rate_limit_bid_interval_ms": 1,
        "rate_limit_bid_user_count": 1000,
        **overrides,
    }
    api, lifespan = await start_api(engine, keys, urls, redis_url, **settings)
    try:
        yield PayRig(api, urls, keys)
    finally:
        await stop_api(api, lifespan)
        await engine.dispose()


@pytest.fixture
async def pay(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[PayRig]:
    async with pay_rig(clean_db, telebirr_keys, redis_url) as rig:
        yield rig
        # every money test ends with clean books (plan §4); one that breaks them on purpose says so
        if not rig.expect_violations:
            assert await rig.violations() == []
