"""Rate limits (B06; B04 decision 2) on Redis, with a per-process fallback. ADR-011.

- **Fixed windows** that start at the first hit: at most `limit` hits per `window_ms`. A burst at a window
  edge can reach 2× the limit; the bid interval (`limit` 1) is exact because its window starts at the bid.
- **Same-request pass** (`token=`): the bid limit stores the request's Idempotency-Key. A retry with the same
  key inside the window passes (it replays its stored answer), so a client that timed out is never told 429.
- **Redis down or slow** (`op_timeout_s`, 100 ms by default): this process's in-memory windows answer instead,
  with the same limits, for `circuit_s` (1 s); then Redis is tried again. Never unlimited, never a 500. With N
  API processes the fallback allows up to N× the limit. One warning per outage, without keys.
- **Keys** are `rl:<policy>:<keyed blake2b(subject)>` (`RATE_LIMIT_KEY_SECRET`): no IP or id can be read
  back from Redis, and nothing about them is logged. IPv6 clients are keyed by their /64 (one subscriber's
  prefix), IPv4-mapped addresses by the IPv4 address.

Call `enforce(request, policy, subject)` in a route **after authentication and before any transaction**: a 429
(`RATE_LIMITED`, `Retry-After` in whole seconds, at least 1) means nothing was changed or stored.

`InFlightCap` is a per-process cap on concurrent calls to a slow dependency (telebirr's auth-code exchange):
over the cap → 503 `INTERNAL` + `Retry-After: 1` before the call is made.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import math
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Final

from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.requests import HTTPConnection

from app.shared.config import Settings
from app.shared.errors import ErrorCode, ProblemError
from app.shared.logging import get_logger

log = get_logger(__name__)

MEMORY_MAX_KEYS: Final = 100_000
SWEEP_EVERY_S: Final = 1.0  # a full sweep of expired windows at most this often (security review L1)

# INCR the window; the first hit sets its expiry. A key that somehow has no TTL gets one
# (never limited forever).
_WINDOW_LUA: Final = """
local c = redis.call('INCR', KEYS[1])
if c == 1 then redis.call('PEXPIRE', KEYS[1], ARGV[1]) end
local t = redis.call('PTTL', KEYS[1])
if t < 0 then redis.call('PEXPIRE', KEYS[1], ARGV[1]); t = tonumber(ARGV[1]) end
return {c, t}
"""
# B16b: give one hit back (never below 0, never a window that has ended).
_RELEASE_LUA: Final = """
local c = tonumber(redis.call('GET', KEYS[1]) or '0')
if c > 0 then redis.call('DECR', KEYS[1]) end
return 0
"""
# One hit per window, remembering which request took it: the same request (token) passes again.
_SAME_REQUEST_LUA: Final = """
if redis.call('SET', KEYS[1], ARGV[2], 'PX', ARGV[1], 'NX') then return {1, 0} end
if redis.call('GET', KEYS[1]) == ARGV[2] then return {1, 0} end
local t = redis.call('PTTL', KEYS[1])
if t < 0 then redis.call('PEXPIRE', KEYS[1], ARGV[1]); t = tonumber(ARGV[1]) end
return {2, t}
"""


@dataclass(frozen=True, slots=True)
class Policy:
    name: str
    limit: int
    window_ms: int

    def __post_init__(self) -> None:
        if type(self.limit) is not int or self.limit < 1:
            raise ValueError("limit must be an int >= 1")
        if type(self.window_ms) is not int or self.window_ms < 1:
            raise ValueError("window_ms must be an int >= 1")


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    retry_after_s: int  # 0 when allowed


def retry_after_s(remaining_ms: int) -> int:
    """Whole seconds to wait, rounded up, at least 1 (`Retry-After` has no fractions)."""
    return max(1, math.ceil(max(0, remaining_ms) / 1000))


def _decide(count: int, limit: int, remaining_ms: int) -> Decision:
    return Decision(True, 0) if count <= limit else Decision(False, retry_after_s(remaining_ms))


class MemoryWindows:
    """The fallback: the same fixed windows in this process. Bounded: expired windows are swept and, if still
    full, the oldest are dropped (a dropped window only makes a limit looser for that one subject)."""

    def __init__(self, max_keys: int = MEMORY_MAX_KEYS, clock: Callable[[], float] = time.monotonic) -> None:
        self._last_sweep = clock()
        # key → (count, reset_at, the token of the hit that opened the window)
        self._windows: OrderedDict[str, tuple[int, float, str | None]] = OrderedDict()
        self._max_keys = max_keys
        self._clock = clock

    def __len__(self) -> int:
        return len(self._windows)

    def hit(self, key: str, policy: Policy, token: str | None = None) -> Decision:
        now = self._clock()
        entry = self._windows.get(key)
        if entry is None or entry[1] <= now:
            entry = (0, now + policy.window_ms / 1000, token)
        count, reset_at, holder = entry
        remaining_ms = math.ceil((reset_at - now) * 1000)
        if token is not None and count >= 1 and holder == token:
            return Decision(True, 0)  # the same request again (a retry with the same Idempotency-Key)
        self._windows[key] = (count + 1, reset_at, holder)
        self._windows.move_to_end(key)
        if len(self._windows) > self._max_keys:
            self._sweep(now)
        return _decide(count + 1, policy.limit, remaining_ms)

    def release(self, key: str) -> None:
        """B16b: one hit back in a window still open (a send that surely never went out)."""
        entry = self._windows.get(key)
        if entry is not None and entry[1] > self._clock() and entry[0] > 0:
            self._windows[key] = (entry[0] - 1, entry[1], entry[2])

    def _sweep(self, now: float) -> None:
        """O(1) per hit when full: drop the oldest window; the full O(n) sweep of expired ones runs at most
        once per `SWEEP_EVERY_S`, so a flood of new subjects can't block the event loop on every request."""
        if now - self._last_sweep >= SWEEP_EVERY_S:
            self._last_sweep = now
            for k in [k for k, (_, reset_at, _) in self._windows.items() if reset_at <= now]:
                del self._windows[k]
        while len(self._windows) > self._max_keys:
            self._windows.popitem(last=False)


def _key(policy: Policy, subject: str, secret: bytes) -> str:
    digest = hashlib.blake2b(subject.encode("utf-8"), digest_size=16, key=secret).hexdigest()
    return f"rl:{policy.name}:{digest}"


class RateLimiter:
    def __init__(
        self,
        redis: Redis | None,
        *,
        op_timeout_s: float = 0.1,
        circuit_s: float = 1.0,
        memory: MemoryWindows | None = None,
        clock: Callable[[], float] = time.monotonic,
        key_secret: bytes = b"",
    ) -> None:
        if len(key_secret) > 64:  # blake2b's key limit
            key_secret = hashlib.sha256(key_secret).digest()
        self._key_secret = key_secret
        self._redis = redis
        self._op_timeout_s = op_timeout_s
        self._circuit_s = circuit_s
        self._memory = memory or MemoryWindows(clock=clock)
        self._clock = clock
        self._skip_redis_until = 0.0
        self._redis_down = False
        self._window: Any = None if redis is None else redis.register_script(_WINDOW_LUA)
        self._token: Any = None if redis is None else redis.register_script(_SAME_REQUEST_LUA)
        self._release: Any = None if redis is None else redis.register_script(_RELEASE_LUA)

    @property
    def using_fallback(self) -> bool:
        return self._redis is None or self._clock() < self._skip_redis_until

    async def hit(self, policy: Policy, subject: str, *, token: str | None = None) -> Decision:
        key = _key(policy, subject, self._key_secret)
        if not self.using_fallback:
            try:
                async with asyncio.timeout(self._op_timeout_s):
                    decision = await self._redis_hit(key, policy, token)
            except (RedisError, OSError, TimeoutError) as exc:
                self._skip_redis_until = self._clock() + self._circuit_s
                if not self._redis_down:
                    self._redis_down = True
                    log.warning("ratelimit.redis_unavailable", error=type(exc).__name__)
            else:
                if self._redis_down:
                    self._redis_down = False
                    log.info("ratelimit.redis_recovered")
                return decision
        return self._memory.hit(key, policy, token)

    async def release(self, policy: Policy, subject: str) -> None:
        """Give one `hit` back (B16b: the SMS budget, for a send that surely never went out), where the next
        hit would go: Redis, or this process's memory while Redis is down. Never below 0; best effort."""
        key = _key(policy, subject, self._key_secret)
        if not self.using_fallback:
            try:
                async with asyncio.timeout(self._op_timeout_s):
                    await self._release(keys=[key])
            except (RedisError, OSError, TimeoutError):
                self._skip_redis_until = self._clock() + self._circuit_s
            else:
                return
        self._memory.release(key)

    async def _redis_hit(self, key: str, policy: Policy, token: str | None) -> Decision:
        if token is None:
            count, ttl = await self._window(keys=[key], args=[policy.window_ms])
            return _decide(int(count), policy.limit, int(ttl))
        if policy.limit != 1:
            raise ValueError("a same-request token works with limit 1 only")
        verdict, ttl = await self._token(keys=[key], args=[policy.window_ms, token])
        return _decide(int(verdict), 1, int(ttl))

    async def check(self, policy: Policy, subject: str, *, token: str | None = None) -> None:
        """429 `RATE_LIMITED` + `Retry-After` when over the limit."""
        decision = await self.hit(policy, subject, token=token)
        if not decision.allowed:
            raise ProblemError(
                ErrorCode.RATE_LIMITED,
                429,
                "too many requests, retry later",
                retry_after=decision.retry_after_s,
            )


class InFlightCap:
    """At most `limit` concurrent calls in this process; the next one gets 503 + `Retry-After: 1` at once."""

    def __init__(self, limit: int) -> None:
        if type(limit) is not int or limit < 1:
            raise ValueError("limit must be an int >= 1")
        self._limit = limit
        self._in_flight = 0

    @property
    def in_flight(self) -> int:
        return self._in_flight

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        if self._in_flight >= self._limit:
            raise ProblemError(ErrorCode.INTERNAL, 503, "busy, retry shortly", retry_after=1)
        self._in_flight += 1
        try:
            yield
        finally:
            self._in_flight -= 1


class QueuedCap:
    """At most `limit` concurrent calls in this process; the next one waits up to `wait_s` for a slot (holding
    nothing but its request), then gets 503 + `Retry-After: 1`. B09d: a burst of genuine webhooks gets
    through, and a flood never holds more than `limit` database connections."""

    def __init__(self, limit: int, wait_s: float) -> None:
        if type(limit) is not int or limit < 1:
            raise ValueError("limit must be an int >= 1")
        self._slots = asyncio.Semaphore(limit)
        self._wait_s = wait_s

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        try:
            async with asyncio.timeout(self._wait_s):
                await self._slots.acquire()
        except TimeoutError:
            raise ProblemError(ErrorCode.INTERNAL, 503, "busy, retry shortly", retry_after=1) from None
        try:
            yield
        finally:
            self._slots.release()


# ---------------------------------------------------------------- app wiring
@dataclass(frozen=True, slots=True)
class Limits:
    """The policies from settings (`limits_from_settings`), by route."""

    bid_drop: Policy
    bid_user: Policy
    login_ip: Policy
    refresh_ip: Policy
    refresh_session: Policy
    me_writes: Policy
    registrations: Policy
    ticket_user: Policy  # B08: POST /live/ticket with a session
    ticket_ip: Policy  # B08: POST /live/ticket without one (spectators), per client IP
    topups: Policy  # B09: POST /wallet/topups, per user
    claims: Policy  # B10: POST /awards/{dropId}/claim and /callback, B23c: PUT …/photo-consent; per user
    support: Policy  # B11: POST /support/cases, per user
    webhook_invalid_ip: Policy  # B09: webhook bodies that don't verify, per client IP
    webhook_invalid_net: Policy  # … per IPv6 /48 (a site is handed that much: review R6)
    webhook_invalid_all: Policy  # … and for everyone together


def limits_from_settings(settings: Settings) -> Limits:
    def per(name: str, count: int, window_s: int) -> Policy:
        return Policy(name, count, window_s * 1000)

    return Limits(
        bid_drop=Policy("bid_drop", 1, settings.rate_limit_bid_interval_ms),
        bid_user=per("bid_user", settings.rate_limit_bid_user_count, settings.rate_limit_bid_user_window_s),
        login_ip=per("login_ip", settings.rate_limit_login_ip_count, settings.rate_limit_login_ip_window_s),
        refresh_ip=per(
            "refresh_ip", settings.rate_limit_refresh_ip_count, settings.rate_limit_refresh_ip_window_s
        ),
        refresh_session=per(
            "refresh_session",
            settings.rate_limit_refresh_session_count,
            settings.rate_limit_refresh_session_window_s,
        ),
        me_writes=per(
            "me_writes", settings.rate_limit_me_writes_count, settings.rate_limit_me_writes_window_s
        ),
        registrations=per(
            "registrations",
            settings.rate_limit_registrations_count,
            settings.rate_limit_registrations_window_s,
        ),
        ticket_user=per(
            "ticket_user", settings.rate_limit_ticket_user_count, settings.rate_limit_ticket_user_window_s
        ),
        ticket_ip=per(
            "ticket_ip", settings.rate_limit_ticket_ip_count, settings.rate_limit_ticket_ip_window_s
        ),
        topups=per("topups", settings.rate_limit_topups_count, settings.rate_limit_topups_window_s),
        claims=per("claims", settings.rate_limit_claims_count, settings.rate_limit_claims_window_s),
        support=per("support", settings.rate_limit_support_count, settings.rate_limit_support_window_s),
        webhook_invalid_ip=per(
            "webhook_invalid_ip",
            settings.rate_limit_webhook_invalid_ip_count,
            settings.rate_limit_webhook_invalid_ip_window_s,
        ),
        webhook_invalid_net=per(
            "webhook_invalid_net",
            settings.rate_limit_webhook_invalid_net_count,
            settings.rate_limit_webhook_invalid_net_window_s,
        ),
        webhook_invalid_all=per(
            "webhook_invalid_all",
            settings.rate_limit_webhook_invalid_all_count,
            settings.rate_limit_webhook_invalid_all_window_s,
        ),
    )


def limiter_of(conn: HTTPConnection) -> RateLimiter:
    limiter = getattr(conn.app.state, "limiter", None)
    if not isinstance(limiter, RateLimiter):
        raise RuntimeError("app.state.limiter is not set (create_app lifespan not run?)")
    return limiter


def limits_of(conn: HTTPConnection) -> Limits:
    limits = getattr(conn.app.state, "limits", None)
    if not isinstance(limits, Limits):
        raise RuntimeError("app.state.limits is not set (create_app not run?)")
    return limits


def rate_subject(host: str) -> str:
    """The per-IP limit subject: an IPv4 address, or the /64 of an IPv6 one (security review M4: a subscriber
    gets a /64, so per-address keys would give unlimited buckets); IPv4-mapped IPv6 → the IPv4 address."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def site_subject(host: str) -> str | None:
    """The wider limit subject of an IPv6 client: its /48, what one site is handed. None for IPv4."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if not isinstance(ip, ipaddress.IPv6Address) or ip.ipv4_mapped is not None:
        return None
    return str(ipaddress.ip_network(f"{ip}/48", strict=False))


def client_site(conn: HTTPConnection) -> str | None:
    return None if conn.client is None else site_subject(conn.client.host)


def client_ip(conn: HTTPConnection) -> str:
    """The client's rate-limit subject, from the address the trusted-proxy middleware left (TRUSTED_PROXY_IPS;
    ADR-011)."""
    return rate_subject(conn.client.host) if conn.client is not None else "unknown"


async def enforce(conn: HTTPConnection, policy: Policy, subject: str, *, token: str | None = None) -> None:
    await limiter_of(conn).check(policy, subject, token=token)
