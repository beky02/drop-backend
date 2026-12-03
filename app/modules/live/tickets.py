"""One-time WebSocket tickets in Redis (TDD §6: usable once, within 60 s; B08 plan §3.1, D5–D7).

- `issue`: `secrets.token_urlsafe(32)` (43 characters), stored as `wst:<sha256 hex>` → `{"u": user_id, "s":
  session_id}` with `PX <ttl> NX`. Only the hash is a key (like refresh tokens), so a Redis dump or a
  `MONITOR` line can't be replayed as a ticket. Every ticket has a session (B21a, ADR-019 §3: no watching
  without paying).
- `redeem`: the format is checked first (junk never reaches Redis), then `GETDEL`: atomic, so a ticket works
  once even when two connections race with it. A stored ticket without a user (a spectator's, minted before
  B21a's deploy and at most `LIVE_TICKET_TTL_S` old) redeems as no ticket: the socket closes 4401 and the
  client gets a new one, which needs a session.

Both bound every Redis call by a timeout: a slow Redis is an error (503 at issue, 1013 at connect), never a
hung request. So does `RedisTickets.ping`, the gateway's self-probe of the redeem path (B30).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Protocol

from redis.asyncio import Redis

from app.shared.logging import get_logger

log = get_logger(__name__)

TICKET_PREFIX: Final = "wst:"
TICKET_BYTES: Final = 32
_TICKET_RE: Final = re.compile(r"[A-Za-z0-9_-]{43}")  # base64url of 32 bytes, no padding


@dataclass(frozen=True, slots=True)
class TicketClaims:
    """Who a ticket was issued to: a signed-in user's session (B21a: there are no spectator tickets)."""

    user_id: uuid.UUID
    session_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class IssuedTicket:
    ticket: str
    expires_at: datetime


class TicketStore(Protocol):
    """What the gateway needs: redeem a ticket once (None = missing, malformed, used or expired), and a round
    trip on the same path for its self-probe (B30)."""

    async def redeem(self, ticket: str) -> TicketClaims | None: ...

    async def ping(self) -> None: ...


def ticket_key(ticket: str) -> str:
    return TICKET_PREFIX + hashlib.sha256(ticket.encode("ascii")).hexdigest()


def is_well_formed(ticket: object) -> bool:
    return isinstance(ticket, str) and _TICKET_RE.fullmatch(ticket) is not None


def _encode(claims: TicketClaims) -> str:
    return json.dumps({"u": str(claims.user_id), "s": str(claims.session_id)}, separators=(",", ":"))


def _decode(raw: bytes | str) -> TicketClaims | None:
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {"u", "s"}:
            raise ValueError("ticket fields")
        user, session = data["u"], data["s"]
        if user is None and session is None:  # a spectator ticket from before B21a: no longer served
            log.info("live_ticket_without_session")
            return None
        return TicketClaims(uuid.UUID(str(user)), uuid.UUID(str(session)))
    except (ValueError, TypeError, AttributeError):
        log.error("live_ticket_unreadable")  # only our own `issue` writes these keys: a bug, never data
        return None


async def issue(
    redis: Redis, claims: TicketClaims, *, ttl_s: int, timeout_s: float, now: datetime
) -> IssuedTicket:
    """Store a new ticket for `claims`. `now` is this process's clock: a ticket's lifetime isn't auction logic
    (Redis's TTL decides; `expires_at` is only a hint for the client). Raises on any Redis failure."""
    ticket = secrets.token_urlsafe(TICKET_BYTES)
    async with asyncio.timeout(timeout_s):
        stored = await redis.set(ticket_key(ticket), _encode(claims), px=ttl_s * 1000, nx=True)
    if not stored:  # 256 random bits colliding with a live ticket: never in practice, never silently
        raise RuntimeError("ticket collision")
    return IssuedTicket(ticket, now + timedelta(seconds=ttl_s))


class RedisTickets:
    """`TicketStore` on Redis: `GETDEL` the ticket's key (the gateway's side)."""

    def __init__(self, redis: Redis, timeout_s: float) -> None:
        self._redis = redis
        self._timeout_s = timeout_s

    async def redeem(self, ticket: str) -> TicketClaims | None:
        """None for a missing, malformed, used or expired ticket. Raises on a Redis failure."""
        if not is_well_formed(ticket):
            return None
        async with asyncio.timeout(self._timeout_s):
            raw = await self._redis.getdel(ticket_key(ticket))
        return None if raw is None else _decode(raw)

    async def ping(self) -> None:
        """B30's self-probe: one `PING` through the redeem path's pool and timeout (never a ticket key).
        Raises on a Redis failure."""
        async with asyncio.timeout(self._timeout_s):
            await self._redis.ping()
