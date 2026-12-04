"""The real API app on the Testcontainers DB with the telebirr mock wired in-process (no sockets).

`api` fixture → `ApiRig`: an `httpx.AsyncClient` on the app (lifespan run with injected resources), the mock
rig (server + adapter + notify sink) and helpers to log in, accept consent and call writes with a fresh
Idempotency-Key.

B05: the app also gets the dev admin public key; `admin_headers(role)` signs admin tokens with its private
half (as the admin identity proxy would), and `create_drop` / `publish` / `scheduled_drop` go through the
admin API. Times are on the DB clock.

B06: the app gets the session's Testcontainers Redis for its rate limiter. Each rig flushes it first (limits
never leak between tests) and clears the 5 s flag cache, so a flag switched by a test is seen at once.
`overrides` set any setting (e.g. low limits for the rate-limit tests).

B16: the app gets an in-memory SMS port (`rig.sms`, `tests/_sms.py`): `otp_request` / `otp_verify` call the
phone login, `phone_session` signs an existing account in by code, `rig.sms.last_code(e164)` reads the code.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.clock import DEFAULT_PHASES
from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.hashchain import iso_ms
from app.core.money import Santim
from app.core.schedule import PHASE_KINDS
from app.entrypoints.api import AppResources, create_app
from app.modules.auth.interface import JwtKeys, load_jwt_keys
from app.modules.flags.interface import clear_cache as clear_flag_cache
from app.modules.live.interface import Feed
from app.modules.wallet.interface import LedgerType, RefType, credit
from app.shared.config import Settings
from app.shared.db import db_now_ms, tx
from tests._db import ADMIN_A, ADMIN_B, DbUrls
from tests._drops import insert_product
from tests._keys import APP_ID, KeySet, MockTelebirrRig, mock_telebirr
from tests._sms import FakeSms
from tools.admin_token import DEV_ADMIN_ID, load_signing_key, mint_admin_token

CONSENT_VERSION = "2026-11-19"
MSISDN = "251912345642"
E164 = "+" + MSISDN  # B16: the normalised form the phone login stores and the SMS port gets


def api_settings(keys: KeySet, urls: DbUrls, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "drop_env": "test",
        "database_url": urls.app,
        "jwt_private_key_path": keys.jwt_private,
        "jwt_public_key_path": keys.jwt_public,
        "admin_jwt_public_key_path": keys.admin_public,
        "telebirr_mode": "mock",
        "telebirr_app_id": APP_ID,
        "telebirr_private_key_path": keys.merchant_private_path,
        "telebirr_public_key_path": keys.telebirr_public_path,
        "consent_version": CONSENT_VERSION,
        "log_json": True,
        "log_level": "DEBUG",
        # B20c (plan D7): the rig runs with safer play on, P5's rules, which the limits, breaks, join and bid
        # suites check; a test of phase 1's off state passes `safer_play_enabled=False`. The processes started
        # from the environment (`tests/_stack.py`) keep the deployment's default, off.
        "safer_play_enabled": True,
        # B31 (plan D9): no in-process cache of the shared reads, so the suites that read after a write see
        # it at once; `tests/integration/test_b31_shared_reads.py` turns it on.
        "public_read_cache_bytes": 0,
    }
    return Settings(_env_file=None, **{**values, **overrides})


@dataclass
class ApiRig:
    client: httpx.AsyncClient
    telebirr: MockTelebirrRig
    settings: Settings
    jwt_keys: JwtKeys
    engine: AsyncEngine
    admin_signer: ec.EllipticCurvePrivateKey | None = field(default=None, repr=False)
    redis: Redis | None = None
    sms: FakeSms = field(default_factory=FakeSms)

    async def login(self, msisdn: str = MSISDN, suffix: str = "") -> dict[str, Any]:
        resp = await self.client.post("/v1/auth/telebirr", json={"authCode": f"test-{msisdn}{suffix}"})
        assert resp.status_code == 200, resp.text
        body: dict[str, Any] = resp.json()
        return body

    # ------------------------------------------------------------------ B16: the phone login
    async def otp_request(
        self, phone: str = E164, locale: str = "en", channel: str = "sms"
    ) -> httpx.Response:
        body = {"phone": phone, "channel": channel, "locale": locale}
        return await self.client.post("/v1/auth/otp/request", json=body)

    async def otp_verify(
        self, code: str, phone: str = E164, key: uuid.UUID | str | None = None
    ) -> httpx.Response:
        headers = {"Idempotency-Key": str(key or uuid.uuid4())}
        return await self.client.post(
            "/v1/auth/otp/verify", json={"phone": phone, "code": code}, headers=headers
        )

    async def phone_session(self, phone: str = E164) -> dict[str, Any]:
        """Sign the account holding `phone` (E.164) in by code; returns the Session."""
        assert (await self.otp_request(phone)).status_code == 202
        resp = await self.otp_verify(self.sms.last_code(phone), phone)
        assert resp.status_code == 200 and resp.json()["result"] == "SIGNED_IN", resp.text
        session: dict[str, Any] = resp.json()["session"]
        return session

    @staticmethod
    def bearer(session: dict[str, Any]) -> dict[str, str]:
        return {"Authorization": f"Bearer {session['accessToken']}"}

    def write_headers(self, session: dict[str, Any], key: uuid.UUID | None = None) -> dict[str, str]:
        return {**self.bearer(session), "Idempotency-Key": str(key or uuid.uuid4())}

    async def consent(self, session: dict[str, Any]) -> None:
        resp = await self.client.post(
            "/v1/me/consent",
            json={"version": CONSENT_VERSION, "isAdult": True},
            headers=self.write_headers(session),
        )
        assert resp.status_code == 204, resp.text

    async def consented_session(self, msisdn: str = MSISDN, *, acknowledged: bool = True) -> dict[str, Any]:
        """A signed-in account that accepted the rules and, unless `acknowledged=False`, ticked "entry fees
        aren't refunded" once (B20b), as every account that has joined has: its joins need no body."""
        session = await self.login(msisdn)
        await self.consent(session)
        if acknowledged:
            await self.acknowledge(session)
        return session

    async def acknowledge(self, session: dict[str, Any]) -> None:
        """B20b: the account's one-time entry-fee tick, set as a join with the body would (test setup)."""
        await acknowledge_user(self.engine, await self.user_id(session))

    async def me(self, session: dict[str, Any]) -> dict[str, Any]:
        resp = await self.client.get("/v1/me", headers=self.bearer(session))
        assert resp.status_code == 200, resp.text
        body: dict[str, Any] = resp.json()
        return body

    # ------------------------------------------------------------------ B05 helpers
    async def user_id(self, session: dict[str, Any]) -> uuid.UUID:
        return uuid.UUID((await self.me(session))["userId"])

    async def fund(self, session: dict[str, Any], amount_santim: int) -> uuid.UUID:
        """TEST_CREDIT the user's wallet (allowed in the test env). Returns the user id."""
        user_id = await self.user_id(session)
        async with tx(self.engine) as conn:
            ref = uuid.uuid4()
            await credit(
                conn, user_id, Santim(amount_santim), LedgerType.TEST_CREDIT, RefType.TEST, ref, f"fund:{ref}"
            )
        return user_id

    async def db_now(self) -> datetime:
        async with self.engine.connect() as conn:
            return await db_now_ms(conn)

    def admin_headers(
        self, role: str = "OPS", key: uuid.UUID | None = None, sub: uuid.UUID = DEV_ADMIN_ID, **claims: Any
    ) -> dict[str, str]:
        assert self.admin_signer is not None
        token = mint_admin_token(self.admin_signer, role=role, sub=sub, **claims)
        return {"Authorization": f"Bearer {token}", "Idempotency-Key": str(key or uuid.uuid4())}

    async def product(self, **kwargs: Any) -> uuid.UUID:
        async with tx(self.engine) as conn:
            return await insert_product(conn, **kwargs)

    async def drop_body(
        self,
        product_id: uuid.UUID | None = None,
        *,
        entry_fee_santim: int = 1000,
        ladder: tuple[int, ...] = DEFAULT_LADDER_SANTIM,
        start_in: timedelta = timedelta(hours=2),
        opens_before_start: timedelta = timedelta(days=1),
        **overrides: Any,
    ) -> dict[str, Any]:
        """A valid `AdminDropCreate` body on the DB clock (overrides use the contract's camelCase names)."""
        start = await self.db_now() + start_in
        body: dict[str, Any] = {
            "productId": str(product_id or await self.product()),
            "startAt": iso_ms(start),
            "registrationOpensAt": iso_ms(start - opens_before_start),
            "ladderSantim": list(ladder),
            "entryFeeSantim": entry_fee_santim,
            "phases": [  # B26c (0.13.36): every phase with its kind, no maxDurationS / minRegistrations
                {"fromS": p.from_s, "resetS": p.reset_s, "kind": kind}
                for p, kind in zip(DEFAULT_PHASES, PHASE_KINDS, strict=True)
            ],
        }
        return {**body, **overrides}

    async def create_drop(self, body: dict[str, Any] | None = None, role: str = "OPS") -> dict[str, Any]:
        resp = await self.client.post(
            "/v1/admin/drops", json=body or await self.drop_body(), headers=self.admin_headers(role)
        )
        assert resp.status_code == 201, resp.text
        out: dict[str, Any] = resp.json()
        return out

    async def publish(self, drop_id: str | uuid.UUID, role: str = "OPS") -> dict[str, Any]:
        resp = await self.client.post(
            f"/v1/admin/drops/{drop_id}/publish",
            json={"reason": "scheduled by test"},
            headers=self.admin_headers(role),
        )
        assert resp.status_code == 200, resp.text
        out: dict[str, Any] = resp.json()
        return out

    async def scheduled_drop(self, **body_kwargs: Any) -> uuid.UUID:
        """Create + publish through the admin API: a SCHEDULED drop, registration open by default."""
        drop = await self.create_drop(await self.drop_body(**body_kwargs))
        await self.publish(drop["id"])
        return uuid.UUID(drop["id"])

    # ------------------------------------------------------------------ B07: two-admin commands
    async def command(
        self,
        drop_id: str | uuid.UUID,
        action: str,
        *,
        reason: str = "paused by the test ops desk",
        approval_id: str | uuid.UUID | None = None,
        sub: uuid.UUID = ADMIN_A,
        role: str = "OPS",
        key: uuid.UUID | None = None,
    ) -> httpx.Response:
        body: dict[str, Any] = {"reason": reason}
        if approval_id is not None:
            body["approvalId"] = str(approval_id)
        return await self.client.post(
            f"/v1/admin/drops/{drop_id}/{action}",
            json=body,
            headers=self.admin_headers(role, key=key, sub=sub),
        )

    async def two_admins(
        self,
        drop_id: str | uuid.UUID,
        action: str,
        *,
        reason: str = "two admins agree on this",
        requester: uuid.UUID = ADMIN_A,
        approver: uuid.UUID = ADMIN_B,
    ) -> dict[str, Any]:
        """Request (admin A, 202) then approve (admin B, 200) a pause / resume / cancel."""
        asked = await self.command(drop_id, action, reason=reason, sub=requester)
        assert asked.status_code == 202, asked.text
        done = await self.command(
            drop_id, action, reason="approved by the second admin", approval_id=asked.json()["approvalId"],
            sub=approver,
        )  # fmt: skip
        assert done.status_code == 200, done.text
        out: dict[str, Any] = done.json()
        return out

    # ------------------------------------------------------------------ B25: the two-admin postpone
    async def postpone(
        self,
        drop_id: str | uuid.UUID,
        start_at: datetime | str,
        *,
        reason: str = "the supplier moved the delivery",
        approval_id: str | uuid.UUID | None = None,
        sub: uuid.UUID = ADMIN_A,
        role: str = "OPS",
        key: uuid.UUID | None = None,
    ) -> httpx.Response:
        body: dict[str, Any] = {
            "startAt": start_at if isinstance(start_at, str) else iso_ms(start_at),
            "reason": reason,
        }
        if approval_id is not None:
            body["approvalId"] = str(approval_id)
        return await self.client.post(
            f"/v1/admin/drops/{drop_id}/postpone",
            json=body,
            headers=self.admin_headers(role, key=key, sub=sub),
        )

    async def two_admin_postpone(
        self,
        drop_id: str | uuid.UUID,
        start_at: datetime,
        *,
        requester: uuid.UUID = ADMIN_A,
        approver: uuid.UUID = ADMIN_B,
    ) -> dict[str, Any]:
        """Request (202) then approve (200) a postpone to `start_at`; returns the 200's `AdminDropRow`."""
        asked = await self.postpone(drop_id, start_at, sub=requester)
        assert asked.status_code == 202, asked.text
        done = await self.postpone(
            drop_id, start_at, reason="approved by the second admin", approval_id=asked.json()["approvalId"],
            sub=approver,
        )  # fmt: skip
        assert done.status_code == 200, done.text
        out: dict[str, Any] = done.json()
        return out


async def age_refresh_tokens(engine: AsyncEngine, seconds: int = 31) -> None:
    """B16g: move every refresh token's times `seconds` back in one UPDATE (the links between a rotation
    and its successor are kept), so the last rotation falls outside `REFRESH_RETRY_WINDOW_S` (30 s), no
    sleep."""
    if type(seconds) is not int or seconds <= 0:
        raise ValueError("seconds must be a positive int")
    back = f"interval '{seconds} seconds'"
    async with engine.begin() as conn:
        await conn.execute(
            text(
                f"UPDATE refresh_tokens SET issued_at = issued_at - {back}, "
                f"expires_at = expires_at - {back}, used_at = used_at - {back}"
            )
        )


async def acknowledge_user(engine: AsyncEngine, user_id: uuid.UUID) -> None:
    """B20b: tick the account once (0018's guard keeps a tick that is already there)."""
    async with tx(engine) as conn:
        await conn.execute(
            text(
                "UPDATE users SET entry_fee_ack_at = date_trunc('milliseconds', clock_timestamp()) "
                "WHERE id = :u AND entry_fee_ack_at IS NULL"
            ),
            {"u": user_id},
        )


async def start_api(
    engine: AsyncEngine,
    keys: KeySet,
    urls: DbUrls,
    redis_url: str | None = None,
    *,
    client: tuple[str, int] = ("127.0.0.1", 123),
    flush_redis: bool = True,
    app_hook: Callable[[FastAPI], None] | None = None,
    drop_feed: Feed | None = None,
    **overrides: Any,
) -> tuple[ApiRig, Any]:
    """`app_hook` sees the app before its first request builds the middleware (B31: the shared-read cache's
    clock, `tests/integration/test_b31_shared_reads.py`). `drop_feed`: the shared-read cache's `drops`
    subscription (B31a, `tests/integration/test_b31a_drop_changes.py`); none by default, so a copy lasts its
    N."""
    settings = api_settings(keys, urls, **overrides)
    rig = mock_telebirr(keys)
    jwt_keys = load_jwt_keys(keys.jwt_private, keys.jwt_public)
    admin_keys = load_jwt_keys(None, keys.admin_public)
    redis: Redis | None = None
    if redis_url is not None:
        redis = Redis.from_url(redis_url, socket_timeout=0.2, socket_connect_timeout=0.2)
        if flush_redis:
            await redis.flushdb()
    clear_flag_cache()
    sms = FakeSms()
    resources = AppResources(
        engine, rig.adapter, jwt_keys, admin_keys=admin_keys, redis=redis, sms=sms, drop_feed=drop_feed
    )
    app = create_app(settings, resources=resources)
    if app_hook is not None:
        app_hook(app)
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    transport = httpx.ASGITransport(app=app, client=client)
    http = httpx.AsyncClient(transport=transport, base_url="http://api")
    signer = load_signing_key(keys.admin_private)
    return ApiRig(http, rig, settings, jwt_keys, engine, admin_signer=signer, redis=redis, sms=sms), lifespan


async def stop_api(rig: ApiRig, lifespan: Any) -> None:
    await rig.client.aclose()
    await rig.telebirr.adapter.aclose()
    await lifespan.__aexit__(None, None, None)
    if rig.redis is not None:
        await rig.redis.aclose()


@pytest.fixture
async def api(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    rig, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url)
    try:
        yield rig
    finally:
        await stop_api(rig, lifespan)
