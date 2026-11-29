"""`POST /drops/{dropId}/bids` (contract 0.4.0).

Consent-gated (`ConsentedUserDep`), Idempotency-Key required, exact body. Rate limits run after
authentication and before anything else (ADR-011): a per-user cap across drops, then one bid per user per drop
per 700 ms, where a retry with the same key passes. B09l: a busy wallet's retry takes the drop again, so each
one first takes another hit of the per-user cap (`may_retry`, between tries, outside any transaction). The
request hash uses the **concrete** path, so one key sent for two drops is "a different request" (422), never a
replay of the other. B18a: `useFreeToken` is ignored, so the hash takes it as `false` whatever was sent: true,
false and absent with one key are one request (and attempts stored before 0.13.2 with `false` still match; one
stored with `true` matches its body's hash as sent, `sent_hash`). B21c: the decision ceiling starts in the
route's first dependency (`_ceiling`), before the session's check (its pool checkout counts) and the rate
limits' Redis calls; only the body's read comes before it.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from fastapi.responses import JSONResponse

from app.modules.auth.interface import ConsentedUserDep
from app.modules.bids import service
from app.modules.bids.schemas import BidAcceptedOut, BidIn
from app.shared.config import settings_of
from app.shared.db import engine_of
from app.shared.errors import PROBLEM_MEDIA_TYPE
from app.shared.idempotency import IdempotencyKey, request_hash
from app.shared.json_body import JsonRoute
from app.shared.ratelimit import enforce, limiter_of, limits_of
from app.shared.schemas import DropIdPath

router = APIRouter(tags=["bids"], route_class=JsonRoute)


async def _ceiling(request: Request) -> service.Ceiling:
    """B21c: when the bid must be decided by. FastAPI solves a route's dependencies in the order they are
    declared, so as the first one this starts before `ConsentedUserDep` (contract-keeper m1)."""
    return service.Ceiling.after_ms(settings_of(request).bid_decision_ceiling_ms)


CeilingDep = Annotated[service.Ceiling, Depends(_ceiling)]


def _hashed(body: BidIn) -> dict[str, object]:
    """What identifies the request: the ignored `useFreeToken` counts as `false` (B18a)."""
    return {**body.model_dump(by_alias=True), "useFreeToken": False}


def _sent(body: BidIn) -> bool | None:
    """`useFreeToken` as the client sent it (None when left out), for the attempt's `client_meta` only."""
    return body.use_free_token if "use_free_token" in body.model_fields_set else None


@router.post("/drops/{dropId}/bids", status_code=201, response_model=BidAcceptedOut)
async def place_bid(
    request: Request,
    ceiling: CeilingDep,  # first: the ceiling starts before the session's check (B21c)
    drop_id: DropIdPath,
    key: IdempotencyKey,
    body: BidIn,
    user: ConsentedUserDep,
) -> JSONResponse:
    limits = limits_of(request)
    await enforce(request, limits.bid_user, str(user.user_id))
    await enforce(request, limits.bid_drop, f"{user.user_id}:{drop_id}", token=key.lower())
    cmd = service.BidCommand(
        user_id=user.user_id,
        drop_id=drop_id,
        key=key.lower(),
        expected_bid_number=body.expected_bid_number,
        use_free_token=_sent(body),
        request_hash=request_hash("POST", f"/drops/{drop_id}/bids", _hashed(body)),
        # an attempt stored before 0.13.2 with `useFreeToken: true` was hashed as sent: it still replays
        sent_hash=request_hash("POST", f"/drops/{drop_id}/bids", body.model_dump(by_alias=True))
        if body.use_free_token
        else None,
        safer_play=settings_of(request).safer_play_enabled,  # B20c: off checks no break or limit
        paid_play_allowed=settings_of(request).paid_play_allowed,  # B20d: production, safer play off: no bid
    )
    after = BackgroundTasks()  # the previous leader's `you`, once the response is sent
    limiter = limiter_of(request)

    async def may_retry() -> bool:
        """B09l: every try of a bid takes the drop, so every retry counts against the per-user cap too."""
        return (await limiter.hit(limits.bid_user, str(user.user_id))).allowed

    result = await service.place_bid(
        engine_of(request), cmd, defer=after.add_task, may_retry=may_retry, ceiling=ceiling
    )
    media = "application/json" if result.status_code < 400 else PROBLEM_MEDIA_TYPE
    return JSONResponse(result.body, status_code=result.status_code, media_type=media, background=after)
