"""B16 (plan §3.4, O10): parallel code checks of one number can't get past the 3-try lock.

Each check takes the number's row `FOR UPDATE NOWAIT`, so a check that finds it held answers 503 at once and
counts nothing; the ones that run do so one at a time. However many guesses race, at most `OTP_MAX_TRIES` are
counted before the lock, and the right code never gets in after it.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import Counter

import pytest
from sqlalchemy import text

from tests._api import E164, ApiRig

pytestmark = pytest.mark.slow


async def test_parallel_wrong_guesses_lock_after_three(api: ApiRig) -> None:
    assert (await api.otp_request()).status_code == 202
    code = api.sms.last_code(E164)
    guesses = [f"{(int(code) + n) % 1_000_000:06d}" for n in range(1, 21)]

    async def go(n: int, guess: str) -> tuple[int, str]:
        # each guess from its own network: the per-number-and-network budget (6 in 10 min) isn't what's tested
        headers = {"Idempotency-Key": str(uuid.uuid4()), "X-Forwarded-For": f"196.189.{n // 256}.{n % 256}"}
        resp = await api.client.post(
            "/v1/auth/otp/verify", json={"phone": E164, "code": guess}, headers=headers
        )
        return resp.status_code, resp.json()["code"]

    seen: Counter[tuple[int, str]] = Counter()
    for rnd in range(10):  # rounds until the lock; every guess from a network of its own
        seen.update(await asyncio.gather(*(go(rnd * len(guesses) + i, g) for i, g in enumerate(guesses))))
        assert set(seen) <= {(400, "INVALID_CODE"), (429, "OTP_LOCKED"), (503, "INTERNAL")}, seen
        async with api.engine.connect() as conn:
            locked = (await conn.execute(text("SELECT locked_until FROM otp_numbers"))).scalar_one()
        if locked is not None:
            break
    else:
        pytest.fail("200 racing wrong guesses never locked the number")
    # every counted wrong try answered INVALID_CODE but the one that locked: never more than max − 1 of them
    assert seen[(400, "INVALID_CODE")] == api.settings.otp_max_tries - 1, seen
    resp = await api.otp_verify(code, key=uuid.uuid4())
    assert resp.status_code == 429 and resp.json()["code"] == "OTP_LOCKED"  # the right code is shut out too
