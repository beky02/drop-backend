"""B16b: the hourly SMS budget on a real Redis (`app/adapters/sms/budget.py`, through `RateLimiter`): one
window for every process (two budgets on one Redis share it), and a send that surely never went out is given
back (`RateLimiter.release`, never below 0). No SMS is sent: the budget alone."""

from __future__ import annotations

import pytest
from redis.asyncio import Redis

from app.adapters.sms.budget import budget_from_settings
from app.core.otp import SMS_PURPOSE
from app.shared.config import Settings

pytestmark = pytest.mark.slow


def _settings(redis_url: str) -> Settings:
    return Settings(
        _env_file=None,
        redis_url=redis_url,
        sms_mode="afromessage",
        afromessage_token="tok-test",
        sms_hourly_budget_login=2,
        sms_hourly_budget_notices=1,
    )


async def test_the_budget_is_shared_and_given_back(redis_url: str) -> None:
    redis = Redis.from_url(redis_url)
    await redis.flushdb()
    await redis.aclose()
    first, second = budget_from_settings(_settings(redis_url)), budget_from_settings(_settings(redis_url))
    try:
        assert await first.take(SMS_PURPOSE) is None
        assert await second.take(SMS_PURPOSE) is None  # the other process's send counted against the same 2
        wait = await first.take(SMS_PURPOSE)
        assert wait is not None and 3500 <= wait <= 3600  # the window's rest, in whole seconds
        for _ in range(5):
            await second.give_back(SMS_PURPOSE)  # never below 0: the 3 hits go back to 0, no further
        assert [await first.take(SMS_PURPOSE) is None for _ in range(3)] == [True, True, False]
        assert await first.take("REMINDER_15M") is None  # the notices' own window
        assert await second.take("RESULT_WON") is not None
    finally:
        await first.aclose()
        await second.aclose()
