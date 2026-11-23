"""`POST /drops/{dropId}/bids` (contract 0.4.0).

Consent-gated (`ConsentedUserDep`), Idempotency-Key required, exact body. Rate limits run after
authentication and before anything else (ADR-011): a per-user cap across drops, then one bid per user per drop
per 700 ms, where a retry with the same key passes. The request hash uses the **concrete** path, so one key
sent for two drops is "a different request" (422), never a replay of the other.
"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse

from app.modules.auth.interface import ConsentedUserDep
from app.modules.bids import service
from app.modules.bids.schemas import BidAcceptedOut, BidIn
from app.shared.db import engine_of
from app.shared.errors import PROBLEM_MEDIA_TYPE
from app.shared.idempotency import IdempotencyKey, request_hash
from app.shared.json_body import JsonRoute
from app.shared.ratelimit import enforce, limits_of
from app.shared.schemas import DropIdPath

router = APIRouter(tags=["bids"], route_class=JsonRoute)


@router.post("/drops/{dropId}/bids", status_code=201, response_model=BidAcceptedOut)
async def place_bid(
    request: Request, drop_id: DropIdPath, key: IdempotencyKey, body: BidIn, user: ConsentedUserDep
) -> JSONResponse:
    limits = limits_of(request)
    await enforce(request, limits.bid_user, str(user.user_id))
    await enforce(request, limits.bid_drop, f"{user.user_id}:{drop_id}", token=key.lower())
    cmd = service.BidCommand(
        user_id=user.user_id,
        drop_id=drop_id,
        key=key.lower(),
        expected_bid_number=body.expected_bid_number,
        use_free_token=body.use_free_token,
        request_hash=request_hash("POST", f"/drops/{drop_id}/bids", body.model_dump(by_alias=True)),
    )
    after = BackgroundTasks()  # the previous leader's `you`, once the response is sent
    result = await service.place_bid(engine_of(request), cmd, defer=after.add_task)
    media = "application/json" if result.status_code < 400 else PROBLEM_MEDIA_TYPE
    return JSONResponse(result.body, status_code=result.status_code, media_type=media, background=after)
