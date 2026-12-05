"""`GET /polls/current` (B34a): the current poll, public and shared.

No auth dependency, so any Authorization header is ignored (the body is the same with or without one: plan §8
reading 2). The anonymous 200 is a shared read (`app/shared/shared_reads.py`, N = 30: plan D2), so a burst of
Home opens costs one database read per 30 s per process. A request with a token isn't served from the cache
(B31's rule): such reads have `/winners`' guards (plan D3), a per-process cap on reads in flight
(`PUBLIC_LOG_MAX_IN_FLIGHT` in size, made on the first read so the app's startup doesn't change) and a
statement time limit; over either, 503 + `Retry-After: 1`, nothing changed. One REPEATABLE READ snapshot.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import DBAPIError

from app.modules.polls import service
from app.shared.config import settings_of
from app.shared.db import engine_of, snapshot, sqlstate_of
from app.shared.errors import ErrorCode, ProblemError
from app.shared.json_body import JsonRoute
from app.shared.ratelimit import InFlightCap
from app.shared.schemas import ApiModel

router = APIRouter(route_class=JsonRoute)


class PollOptionOut(ApiModel):
    id: str
    label: str
    votes: int
    percent: int


class PollOut(ApiModel):
    id: str
    title: str
    ends_at: str
    total_votes: int
    options: list[PollOptionOut]


class CurrentPollOut(BaseModel):
    poll: PollOut | None


def _cap(request: Request) -> InFlightCap:
    """The read's own per-process cap, made on the first read (no await between the check and the set)."""
    cap = getattr(request.app.state, "polls_in_flight", None)
    if cap is None:
        cap = InFlightCap(settings_of(request).public_log_max_in_flight)
        request.app.state.polls_in_flight = cap
    if not isinstance(cap, InFlightCap):
        raise RuntimeError("app.state.polls_in_flight is not an InFlightCap")
    return cap


@router.get("/polls/current", tags=["polls"], response_model=CurrentPollOut)
async def current(request: Request) -> JSONResponse:
    try:
        async with _cap(request).slot(), snapshot(engine_of(request)) as conn:
            body = await service.current_body(conn)
    except DBAPIError as exc:
        if sqlstate_of(exc) != service.QUERY_CANCELED:
            raise
        raise ProblemError(ErrorCode.INTERNAL, 503, "busy, retry shortly", retry_after=1) from None
    return JSONResponse({"poll": body})
