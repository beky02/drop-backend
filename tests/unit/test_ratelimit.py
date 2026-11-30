"""`app.shared.ratelimit` without Redis (B06 criterion 6, unit level): fixed windows, `Retry-After`,
the same-request pass, the fallback circuit, the memory bound, the in-flight cap and the settings."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError

from app.shared.config import Settings
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ratelimit import (
    SWEEP_EVERY_S,
    Decision,
    InFlightCap,
    MemoryWindows,
    Policy,
    RateLimiter,
    _key,
    limits_from_settings,
    rate_subject,
    retry_after_s,
)


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


THREE_PER_10S = Policy("p", 3, 10_000)
BID = Policy("bid_drop", 1, 700)


# ------------------------------------------------------------------ policy, retry-after
def test_policy_validation() -> None:
    for bad in ({"limit": 0, "window_ms": 1}, {"limit": 1, "window_ms": 0}, {"limit": True, "window_ms": 1}):
        with pytest.raises(ValueError):
            Policy("x", **bad)


@pytest.mark.parametrize(("ms", "s"), [(0, 1), (1, 1), (700, 1), (1000, 1), (1001, 2), (59_999, 60), (-5, 1)])
def test_retry_after_rounds_up_to_whole_seconds(ms: int, s: int) -> None:
    assert retry_after_s(ms) == s


# ------------------------------------------------------------------ memory windows
def test_fixed_window_allows_limit_then_refuses_until_it_ends() -> None:
    clock = FakeClock()
    mem = MemoryWindows(clock=clock)
    assert [mem.hit("k", THREE_PER_10S).allowed for _ in range(3)] == [True, True, True]
    refused = mem.hit("k", THREE_PER_10S)
    assert refused == Decision(False, 10)
    clock.advance(9.2)
    assert mem.hit("k", THREE_PER_10S) == Decision(False, 1)  # 0.8 s left → 1
    clock.advance(0.8)
    assert mem.hit("k", THREE_PER_10S).allowed  # a new window


def test_subjects_are_independent() -> None:
    mem = MemoryWindows(clock=FakeClock())
    assert mem.hit("a", BID).allowed
    assert not mem.hit("a", BID).allowed
    assert mem.hit("b", BID).allowed


def test_same_request_token_passes_in_its_window() -> None:
    clock = FakeClock()
    mem = MemoryWindows(clock=clock)
    assert mem.hit("u:d", BID, token="key-1").allowed
    assert mem.hit("u:d", BID, token="key-1").allowed  # the same request retried
    refused = mem.hit("u:d", BID, token="key-2")
    assert not refused.allowed and refused.retry_after_s == 1
    assert mem.hit("u:d", BID, token="key-1").allowed  # still the window's own request
    clock.advance(0.7)
    assert mem.hit("u:d", BID, token="key-2").allowed  # the window ended


def test_memory_is_bounded() -> None:
    clock = FakeClock()
    mem = MemoryWindows(max_keys=5, clock=clock)
    for i in range(5):
        mem.hit(f"k{i}", BID)
    clock.advance(SWEEP_EVERY_S)  # all expired, and a sweep is due
    mem.hit("new", BID)
    assert len(mem) == 1  # swept
    for i in range(10):
        mem.hit(f"live{i}", THREE_PER_10S)
    assert len(mem) == 5  # oldest dropped, never more than the bound


def test_full_sweep_runs_at_most_once_per_second() -> None:
    """Security review L1: when full, a new subject drops the oldest window (O(1)); expired ones are swept at
    most once per `SWEEP_EVERY_S`, so a flood of subjects can't make every request O(n)."""
    clock = FakeClock()
    mem = MemoryWindows(max_keys=3, clock=clock)
    clock.advance(SWEEP_EVERY_S)
    mem.hit("a", BID)  # a sweep runs here (nothing expired)
    mem.hit("b", THREE_PER_10S)
    mem.hit("c", THREE_PER_10S)
    clock.advance(0.8)  # "a" (700 ms) expired, but the next sweep isn't due
    mem.hit("d", THREE_PER_10S)
    assert len(mem) == 3  # "a" dropped as the oldest, not by a sweep


def test_subject_hash_is_keyed() -> None:
    """Security review L4: without the secret, a key can't be matched to an IP by enumerating addresses."""
    assert _key(BID, "203.0.113.7", b"one") != _key(BID, "203.0.113.7", b"two")
    assert _key(BID, "203.0.113.7", b"one") == _key(BID, "203.0.113.7", b"one")
    assert "203.0.113.7" not in _key(BID, "203.0.113.7", b"one")


@pytest.mark.parametrize(
    ("host", "subject"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:ffff::1", "2001:db8:1:2::/64"),  # same /64 → same bucket
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("unknown", "unknown"),
    ],
)
def test_rate_subject_keys_ipv6_by_64(host: str, subject: str) -> None:
    assert rate_subject(host) == subject


# ------------------------------------------------------------------ limiter + fallback
class BrokenRedis:
    """A Redis whose scripts always fail (connection refused)."""

    def __init__(self) -> None:
        self.calls = 0

    def register_script(self, _: str) -> Any:
        async def run(**_: Any) -> Any:
            self.calls += 1
            raise RedisConnectionError("refused")

        return run


class SlowRedis:
    def register_script(self, _: str) -> Any:
        async def run(**_: Any) -> Any:
            import asyncio

            await asyncio.sleep(10)

        return run


async def test_without_redis_the_memory_windows_limit() -> None:
    limiter = RateLimiter(None, clock=FakeClock())
    assert limiter.using_fallback
    assert (await limiter.hit(BID, "u")).allowed
    assert not (await limiter.hit(BID, "u")).allowed


async def test_redis_errors_fall_back_and_open_a_circuit() -> None:
    clock = FakeClock()
    redis = BrokenRedis()
    limiter = RateLimiter(redis, clock=clock, circuit_s=1.0)  # type: ignore[arg-type]
    assert (await limiter.hit(BID, "u")).allowed  # Redis failed → memory answered
    assert redis.calls == 1 and limiter.using_fallback
    assert not (await limiter.hit(BID, "u")).allowed  # still limited, by memory, without trying Redis
    assert redis.calls == 1
    clock.advance(1.0)
    assert (await limiter.hit(BID, "other")).allowed  # circuit closed: Redis tried again (and failed again)
    assert redis.calls == 2


async def test_slow_redis_times_out_into_the_fallback() -> None:
    limiter = RateLimiter(SlowRedis(), op_timeout_s=0.01, clock=FakeClock())  # type: ignore[arg-type]
    assert (await limiter.hit(BID, "u")).allowed
    assert not (await limiter.hit(BID, "u")).allowed


async def test_check_raises_429_with_retry_after() -> None:
    limiter = RateLimiter(None, clock=FakeClock())
    await limiter.check(THREE_PER_10S, "u")
    await limiter.check(THREE_PER_10S, "u")
    await limiter.check(THREE_PER_10S, "u")
    with pytest.raises(ProblemError) as err:
        await limiter.check(THREE_PER_10S, "u")
    assert err.value.code is ErrorCode.RATE_LIMITED
    assert err.value.status == 429 and err.value.retry_after == 10


async def test_token_needs_limit_1_on_redis() -> None:
    class OkRedis:
        def register_script(self, _: str) -> Any:
            async def run(**_: Any) -> Any:
                return [1, 0]

            return run

    limiter = RateLimiter(OkRedis(), clock=FakeClock())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="limit 1"):
        await limiter.hit(THREE_PER_10S, "u", token="k")


# ------------------------------------------------------------------ in-flight cap
async def test_in_flight_cap() -> None:
    cap = InFlightCap(2)
    async with cap.slot(), cap.slot():
        assert cap.in_flight == 2
        with pytest.raises(ProblemError) as err:
            async with cap.slot():
                pass  # pragma: no cover - never entered
        assert err.value.status == 503 and err.value.retry_after == 1
    assert cap.in_flight == 0
    with pytest.raises(ValueError):
        InFlightCap(0)


async def test_in_flight_slot_is_released_on_error() -> None:
    cap = InFlightCap(1)
    with pytest.raises(RuntimeError):
        async with cap.slot():
            raise RuntimeError("telebirr blew up")
    assert cap.in_flight == 0


# ------------------------------------------------------------------ settings
def test_default_limits() -> None:
    limits = limits_from_settings(Settings(_env_file=None))
    assert limits.bid_drop == Policy("bid_drop", 1, 700)
    assert limits.bid_user == Policy("bid_user", 10, 1000)
    assert limits.login_ip == Policy("login_ip", 600, 60_000)
    assert limits.refresh_ip == Policy("refresh_ip", 600, 60_000)
    assert limits.refresh_session == Policy("refresh_session", 10, 60_000)
    assert limits.me_writes == Policy("me_writes", 30, 60_000)
    assert limits.registrations == Policy("registrations", 20, 60_000)
    assert limits.ticket_user == Policy("ticket_user", 30, 60_000)  # B08
    assert limits.ticket_ip == Policy("ticket_ip", 600, 60_000)


@pytest.mark.parametrize(
    ("env", "value"),
    [
        ("RATE_LIMIT_BID_INTERVAL_MS", "0"),
        ("RATE_LIMIT_LOGIN_IP_COUNT", "0"),
        ("TELEBIRR_MAX_IN_FLIGHT", "0"),
    ],
)
def test_limit_settings_are_positive(monkeypatch: pytest.MonkeyPatch, env: str, value: str) -> None:
    monkeypatch.setenv(env, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


# ------------------------------------------------------------------ B16b: release
def test_release_gives_one_hit_back_in_an_open_window() -> None:
    clock = FakeClock()
    mem = MemoryWindows(clock=clock)
    for _ in range(3):
        mem.hit("k", THREE_PER_10S)
    mem.release("k")
    assert mem.hit("k", THREE_PER_10S).allowed  # the third slot again
    assert not mem.hit("k", THREE_PER_10S).allowed
    mem.release("nobody")  # no window: nothing happens
    clock.advance(10)
    mem.release("k")  # an ended window isn't touched
    assert [mem.hit("k", THREE_PER_10S).allowed for _ in range(4)] == [True, True, True, False]


def test_release_never_goes_below_zero() -> None:
    mem = MemoryWindows(clock=FakeClock())
    mem.hit("k", THREE_PER_10S)
    for _ in range(5):
        mem.release("k")
    assert [mem.hit("k", THREE_PER_10S).allowed for _ in range(4)] == [True, True, True, False]


async def test_limiter_release_without_redis_uses_memory() -> None:
    limiter = RateLimiter(None, clock=FakeClock())
    assert (await limiter.hit(BID, "u")).allowed
    await limiter.release(BID, "u")
    assert (await limiter.hit(BID, "u")).allowed


async def test_limiter_release_falls_back_when_redis_fails() -> None:
    clock = FakeClock()
    redis = BrokenRedis()
    limiter = RateLimiter(redis, clock=clock, circuit_s=1.0)  # type: ignore[arg-type]
    await limiter.release(BID, "u")  # Redis failed: the circuit opens, memory has nothing to give back
    assert redis.calls == 1 and limiter.using_fallback
    assert (await limiter.hit(BID, "u")).allowed
    await limiter.release(BID, "u")
    assert (await limiter.hit(BID, "u")).allowed and redis.calls == 1
