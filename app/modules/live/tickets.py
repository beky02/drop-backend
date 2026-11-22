"""One-time WebSocket tickets in Redis (TDD §6: usable once, within 60 s; B08 plan §3.1, D5–D7).

- `issue`: `secrets.token_urlsafe(32)` (43 characters), stored as `wst:<sha256 hex>` →
  `{"u": user_id | null, "s": session_id | null}` with `PX <ttl> NX`. Only the hash is a key (like refresh
  tokens), so a Redis dump or a `MONITOR` line can't be replayed as a ticket. A spectator ticket has no user.
- `redeem`: the format is checked first (junk never reaches Redis), then `GETDEL`: atomic, so a ticket works
  once even when two connections race with it.

Both bound every Redis call by a timeout: a slow Redis is an error (503 at issue, 1013 at connect), never a
hung request.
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
    """Who a ticket was issued to: a signed-in user's session, or nobody (a spectator)."""

    user_id: uuid.UUID | None
    session_id: uuid.UUID | None

    def __post_init__(self) -> None:
        if (self.user_id is None) != (self.session_id is None):
            raise ValueError("a ticket has both a user and a session, or neither")

    @property
    def is_spectator(self) -> bool:
        return self.user_id is None


SPECTATOR: Final = TicketClaims(None, None)


@dataclass(frozen=True, slots=True)
class IssuedTicket:
    ticket: str
    expires_at: datetime


class TicketStore(Protocol):
    """What the gateway needs: redeem a ticket once (None = missing, malformed, used or expired)."""

    async def redeem(self, ticket: str) -> TicketClaims | None: ...


def ticket_key(ticket: str) -> str:
    return TICKET_PREFIX + hashlib.sha256(ticket.encode("ascii")).hexdigest()


def is_well_formed(ticket: object) -> bool:
    return isinstance(ticket, str) and _TICKET_RE.fullmatch(ticket) is not None


def _encode(claims: TicketClaims) -> str:
    def opt(value: uuid.UUID | None) -> str | None:
        return None if value is None else str(value)

    return json.dumps({"u": opt(claims.user_id), "s": opt(claims.session_id)}, separators=(",", ":"))


def _decode(raw: bytes | str) -> TicketClaims | None:
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {"u", "s"}:
            raise ValueError("ticket fields")
        user, session = data["u"], data["s"]
        return TicketClaims(
            None if user is None else uuid.UUID(str(user)),
            None if session is None else uuid.UUID(str(session)),
        )
    except (ValueError, TypeError):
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
