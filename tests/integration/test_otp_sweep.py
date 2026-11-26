"""B16 (ADR-018 D5): the worker's sweep deletes the phone login's secrets once they expire, nothing live."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.auth.interface import purge_expired_logins
from tests._api import E164, ApiRig

pytestmark = pytest.mark.slow


async def _count(api: ApiRig, table: str, where: str = "true") -> int:
    async with api.engine.connect() as conn:
        sql = f"SELECT count(*) FROM {table} WHERE {where}"
        return int((await conn.execute(text(sql))).scalar_one())


async def _age(api: ApiRig, sql: str) -> None:
    async with api.engine.begin() as conn:
        await conn.execute(text(sql))


async def test_sweep_keeps_what_is_live(api: ApiRig) -> None:
    assert (await api.otp_request()).status_code == 202
    assert (await api.otp_verify(api.sms.last_code(E164), key=uuid.uuid4())).status_code == 200
    swept = await purge_expired_logins(api.engine)
    assert swept.total == 0
    assert await _count(api, "otp_numbers", "replay_until IS NOT NULL") == 1
    assert await _count(api, "signup_tokens") == 1 and await _count(api, "otp_sends") == 1


async def test_sweep_deletes_expired_codes_tokens_and_replay_state(
    api: ApiRig, migrator_engine: AsyncEngine
) -> None:
    assert (await api.otp_request()).status_code == 202
    code = api.sms.last_code(E164)
    assert (await api.otp_verify(code)).status_code == 200  # a sign-up token and replay state
    await _age(
        api,
        "UPDATE otp_numbers SET replay_until = replay_until - interval '3 minutes', "
        "code_expires_at = code_expires_at - interval '6 minutes'",
    )
    await _age(
        api,
        "UPDATE signup_tokens SET expires_at = expires_at - interval '16 minutes', "
        "created_at = created_at - interval '16 minutes'",
    )
    async with migrator_engine.begin() as conn:  # the app role never changes a send (migration 0014)
        await conn.execute(text("UPDATE otp_sends SET sent_at = sent_at - interval '25 hours'"))
    swept = await purge_expired_logins(api.engine)
    assert (swept.replays, swept.codes, swept.numbers, swept.sends, swept.signup_tokens) == (1, 1, 1, 1, 1)
    for table in ("otp_numbers", "otp_sends", "signup_tokens"):
        assert await _count(api, table) == 0, table
    assert (await purge_expired_logins(api.engine)).total == 0  # a repeated run is harmless


async def test_sweep_keeps_a_lock_and_recent_wrong_tries(api: ApiRig) -> None:
    assert (await api.otp_request()).status_code == 202
    code = api.sms.last_code(E164)
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"
    for _ in range(3):
        await api.otp_verify(wrong)
    await purge_expired_logins(api.engine)
    assert await _count(api, "otp_numbers", "locked_until IS NOT NULL") == 1  # locked: kept
    await _age(api, "UPDATE otp_numbers SET locked_until = clock_timestamp() - interval '1 second'")
    await purge_expired_logins(api.engine)
    assert await _count(api, "otp_numbers") == 0  # lock over, no tries in a row left


async def test_sweep_forgets_wrong_tries_after_a_day(api: ApiRig) -> None:
    assert (await api.otp_request()).status_code == 202
    code = api.sms.last_code(E164)
    await api.otp_verify(f"{(int(code) + 1) % 1_000_000:06d}")
    await _age(api, "UPDATE otp_numbers SET code_expires_at = clock_timestamp() - interval '1 second'")
    await purge_expired_logins(api.engine)
    assert await _count(api, "otp_numbers", "wrong_tries = 1") == 1  # a try from minutes ago is kept
    await _age(api, "UPDATE otp_numbers SET updated_at = clock_timestamp() - interval '25 hours'")
    await purge_expired_logins(api.engine)
    assert await _count(api, "otp_numbers") == 0
