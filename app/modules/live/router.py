"""`POST /live/ticket` (B08 plan §3.1, D5–D7): a one-time WebSocket ticket, in the API process.

- Optional session (`OptionalUserDep`): no Authorization header → a spectator ticket; a header that doesn't
  verify → 401; a suspended or closed account → 403. No consent gate and no Idempotency-Key (the contract):
  every call mints a new ticket and nothing durable changes.
- Rate limited before anything is stored: per user, or per client IP without a session (ADR-011).
- Redis down or slow → 503 `INTERNAL` + `Retry-After: 1`.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.hashchain import iso_ms
from app.modules.auth.interface import OptionalUserDep
from app.modules.live.schemas import TicketOut
from app.modules.live.tickets import SPECTATOR, TicketClaims, issue
from app.shared.config import settings_of
from app.shared.errors import ErrorCode, ProblemError
from app.shared.json_body import JsonRoute
from app.shared.logging import get_logger
from app.shared.ratelimit import client_ip, enforce, limits_of

log = get_logger(__name__)

router = APIRouter(tags=["live"], route_class=JsonRoute)


def _busy() -> ProblemError:
    return ProblemError(ErrorCode.INTERNAL, 503, "busy, retry shortly", retry_after=1)


@router.post("/live/ticket", response_model=TicketOut)
async def live_ticket(request: Request, user: OptionalUserDep) -> TicketOut:
    limits = limits_of(request)
    if user is None:
        await enforce(request, limits.ticket_ip, client_ip(request))
        claims = SPECTATOR
    else:
        await enforce(request, limits.ticket_user, str(user.user_id))
        claims = TicketClaims(user.user_id, user.session_id)
    settings = settings_of(request)
    redis = getattr(request.app.state, "redis", None)
    if not isinstance(redis, Redis):
        log.warning("live_ticket_no_redis")
        raise _busy()
    try:
        # this process's clock is fine here: a ticket's lifetime isn't auction logic (Redis's TTL decides)
        issued = await issue(
            redis,
            claims,
            ttl_s=settings.live_ticket_ttl_s,
            timeout_s=settings.live_redis_timeout_ms / 1000,
            now=datetime.now(UTC),
        )
    except (RedisError, OSError, TimeoutError) as exc:
        log.warning("live_ticket_redis_unavailable", error=type(exc).__name__)
        raise _busy() from None
    return TicketOut(
        ticket=issued.ticket,
        url=f"{settings.live_ws_url}?ticket={issued.ticket}",
        expires_at=iso_ms(issued.expires_at),
    )
