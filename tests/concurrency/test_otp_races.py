"""B16 (concurrency review M4): the phone login's races, forced. A holder connection takes the row the request
needs; the request is seen waiting in `pg_locks`; then the holder acts and lets go.

- A replay waiting on its first session while that session is logged out answers CODE_EXPIRED (it re-reads the
  row after the lock), and one waiting while the holder only rolls back mints (and revokes the first).
- A request whose number row the sweep deletes between its insert and its lock creates the row again (202).
- A code SMS that fails and whose compensation can't get the row answers 500, never the 503 that promises the
  resend wait was lifted.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.modules.auth.hashing import AuthHasher
from app.shared.ids import uuid7
from app.shared.ports import SmsUnavailable
from tests._api import E164, ApiRig

pytestmark = pytest.mark.slow


async def _waiters(engine: AsyncEngine) -> int:
    async with engine.connect() as probe:
        return int(
            (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE NOT granted "
                        "AND locktype IN ('tuple', 'transactionid', 'relation')"
                    )
                )
            ).scalar_one()
        )


async def _until_waiting(engine: AsyncEngine) -> None:
    for _ in range(100):  # the request's lock wait is bounded on the server side (2 s lock_timeout)
        if await _waiters(engine) >= 1:
            return
        await asyncio.sleep(0.01)
    pytest.fail("the request never waited on the holder's lock")


async def _phone_account(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO users (id, msisdn, handle, kyc_level) VALUES (:id, :m, 'Race_1', 0)"),
            {"id": uuid7(), "m": E164},
        )


async def _signed_in(api: ApiRig, key: uuid.UUID) -> tuple[str, dict[str, Any]]:
    assert (await api.otp_request()).status_code == 202
    code = api.sms.last_code(E164)
    resp = await api.otp_verify(code, key=key)
    assert resp.json()["result"] == "SIGNED_IN", resp.text
    return code, resp.json()["session"]


async def _hold_sessions(holder: AsyncConnection) -> None:
    await holder.execute(text("SELECT 1 FROM auth_sessions FOR NO KEY UPDATE"))


async def test_replay_waiting_on_a_logout_answers_code_expired(api: ApiRig) -> None:
    await _phone_account(api.engine)
    key = uuid.uuid4()
    code, _first = await _signed_in(api, key)
    async with api.engine.connect() as holder:
        await _hold_sessions(holder)
        replay = asyncio.create_task(api.otp_verify(code, key=key))
        await _until_waiting(api.engine)
        await holder.execute(
            text("UPDATE auth_sessions SET revoked_at = clock_timestamp(), revoke_reason = 'LOGOUT'")
        )
        await holder.commit()
        resp = await replay
    assert resp.status_code == 400 and resp.json()["code"] == "CODE_EXPIRED"


async def test_replay_waiting_on_a_held_session_then_mints(api: ApiRig) -> None:
    await _phone_account(api.engine)
    key = uuid.uuid4()
    code, first = await _signed_in(api, key)
    async with api.engine.connect() as holder:
        await _hold_sessions(holder)
        replay = asyncio.create_task(api.otp_verify(code, key=key))
        await _until_waiting(api.engine)
        await holder.rollback()
        resp = await replay
    assert resp.json()["result"] == "SIGNED_IN"
    again = await api.client.post("/v1/auth/refresh", json={"refreshToken": first["refreshToken"]})
    assert again.status_code == 401  # the first family is REPLAYED


async def test_request_recreates_a_row_the_sweep_deleted_under_it(api: ApiRig) -> None:
    phone_hash = AuthHasher(api.settings.auth_hash_secret).phone(E164)
    async with api.engine.begin() as conn:  # an idle row, as the sweep finds them
        await conn.execute(text("INSERT INTO otp_numbers (phone_hash) VALUES (:p)"), {"p": phone_hash})
    async with api.engine.connect() as holder:
        await holder.execute(
            text("SELECT 1 FROM otp_numbers WHERE phone_hash = :p FOR UPDATE"), {"p": phone_hash}
        )
        request = asyncio.create_task(api.otp_request())
        await _until_waiting(api.engine)  # its insert found the row (a conflict) and its lock waits
        await holder.execute(text("DELETE FROM otp_numbers WHERE phone_hash = :p"), {"p": phone_hash})
        await holder.commit()
        resp = await request
    assert resp.status_code == 202, resp.text
    assert api.sms.last_code(E164)


class _HoldingSms:
    """Fails the send after taking the number's row in another connection, so the compensation can't."""

    def __init__(self, engine: AsyncEngine, phone_hash: bytes) -> None:
        self.engine, self.phone_hash = engine, phone_hash
        self.holder: AsyncConnection | None = None

    async def send_sms(self, msisdn: str, text_: str, *, purpose: str, locale: str) -> str:
        self.holder = await self.engine.connect()
        await self.holder.execute(
            text("SELECT 1 FROM otp_numbers WHERE phone_hash = :p FOR UPDATE"), {"p": self.phone_hash}
        )
        raise SmsUnavailable("test: refused")

    async def aclose(self) -> None:
        return None


async def test_failed_compensation_answers_500_not_503(api: ApiRig) -> None:
    phone_hash = AuthHasher(api.settings.auth_hash_secret).phone(E164)
    holding = _HoldingSms(api.engine, phone_hash)
    app = api.client._transport.app  # type: ignore[attr-defined]
    real, app.state.sms = app.state.sms, holding
    try:
        resp = await api.otp_request()
    finally:
        app.state.sms = real
        if holding.holder is not None:
            await holding.holder.rollback()
            await holding.holder.close()
    assert resp.status_code == 500, resp.text  # the 503 would promise the resend wait was lifted
    assert "retry-after" not in resp.headers
