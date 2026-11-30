"""The global hourly SMS budget (B16b plan D4; ADR-018 "As built" 3): a ceiling on what a paid provider sends,
for all numbers and all networks together, taken before each send.

- **Two windows, both the owner's numbers:** login codes (`core.otp.SMS_PURPOSE`) and everything else (the
  notices), `SMS_HOURLY_BUDGET_LOGIN` and `SMS_HOURLY_BUDGET_NOTICES`. Apart, so a T−15 reminder burst never
  locks the phone login out, and a flood of code requests never eats the reminders.
- **Shared by every process** through `RateLimiter` on Redis (fixed one-hour windows from the first send; the
  key is keyed-hashed, ADR-011). Redis down or slow → this process's memory answers for that spell, so N
  processes may send up to N× the budget then, as every rate limit does.
- **Spent** → `take` is False: the adapter raises `SmsUnavailable` (surely not sent) before any request, so a
  login code is voided and uncounted (B16) and a notice waits for the worker's retry. One warning per window
  kind per spell, with no number.
"""

from __future__ import annotations

from typing import Final, Literal

from redis.asyncio import Redis

from app.core.otp import SMS_PURPOSE
from app.shared.config import Settings
from app.shared.logging import get_logger
from app.shared.ratelimit import Policy, RateLimiter

log = get_logger(__name__)

HOUR_MS: Final = 3_600_000
BUDGET_SUBJECT: Final = "all"  # one window for everyone: the budget is global
BudgetKind = Literal["login", "notices"]


def budget_kind(purpose: str) -> BudgetKind:
    """Which window a send counts against: a login code, or anything else."""
    return "login" if purpose == SMS_PURPOSE else "notices"


class SmsBudget:
    def __init__(
        self,
        limiter: RateLimiter,
        *,
        login_per_hour: int,
        notices_per_hour: int,
        redis: Redis | None = None,
    ) -> None:
        self._limiter = limiter
        self._policies: dict[BudgetKind, Policy] = {
            "login": Policy("sms_budget_login", login_per_hour, HOUR_MS),
            "notices": Policy("sms_budget_notices", notices_per_hour, HOUR_MS),
        }
        self._spent: set[BudgetKind] = set()  # the windows refused since their last pass: warned once
        self._redis = redis  # owned (closed by `aclose`) when built from the settings

    async def take(self, purpose: str) -> bool:
        """Count one send against its window; False (and nothing to send) when that window is spent."""
        kind = budget_kind(purpose)
        decision = await self._limiter.hit(self._policies[kind], BUDGET_SUBJECT)
        if decision.allowed:
            self._spent.discard(kind)
            return True
        if kind not in self._spent:
            self._spent.add(kind)
            log.warning("sms.budget_spent", budget=kind, retry_after_s=decision.retry_after_s)
        return False

    async def aclose(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()


def budget_from_settings(settings: Settings) -> SmsBudget:
    """The budget of a process that sends through a paid provider: its own lazy Redis client (connecting waits
    for the first send), bounded by `REDIS_OP_TIMEOUT_MS` like the API's limiter."""
    login, notices = settings.sms_hourly_budget_login, settings.sms_hourly_budget_notices
    if login is None or notices is None:  # the settings refuse SMS_MODE=afromessage without them
        raise ValueError("SMS_HOURLY_BUDGET_LOGIN and SMS_HOURLY_BUDGET_NOTICES must be set")
    timeout_s = settings.redis_op_timeout_ms / 1000
    redis: Redis = Redis.from_url(
        settings.redis_url, socket_timeout=timeout_s, socket_connect_timeout=timeout_s
    )
    limiter = RateLimiter(
        redis, op_timeout_s=timeout_s, key_secret=settings.rate_limit_key_secret.encode("utf-8")
    )
    return SmsBudget(limiter, login_per_hour=login, notices_per_hour=notices, redis=redis)
