"""`GET /polls/current` (B34a): the current poll, public and shared.

No auth dependency, so any Authorization header is ignored (the body is the same with or without one: plan §8
reading 2). The anonymous 200 is a shared read (`app/shared/shared_reads.py`, N = 30: plan D2), so a burst of
Home opens costs one database read per 30 s per process. A request with a token, or with any query (the cache
keys only the route's own parameters, and this route has none), isn't served from the cache (B31's rule): such
reads have `/winners`' guards (plan D3), a per-process cap on reads in flight and a statement time limit; over
either, 503 + `Retry-After: 1`, nothing changed. Two caps of `POLL_READS_MAX_IN_FLIGHT` each (security
review m1): one for the read the cache can keep (no Authorization header, no query: the single-flight leader),
one for the rest, so a flood that bypasses the cache never takes the slot the shared copy is refreshed with
(together they hold what the one cap of `PUBLIC_LOG_MAX_IN_FLIGHT`, 4, held). Both are made on the first
read, so the app's startup doesn't change. One REPEATABLE READ snapshot.
"""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import DBAPIError

from app.modules.polls import service
from app.shared.db import engine_of, snapshot, sqlstate_of
from app.shared.errors import ErrorCode, ProblemError
from app.shared.json_body import JsonRoute
from app.shared.ratelimit import InFlightCap
from app.shared.schemas import ApiModel
from app.shared.shared_reads import has_authorization, normal_query

router = APIRouter(route_class=JsonRoute)

POLL_READS_MAX_IN_FLIGHT: Final = 2  # each of the two caps
SHARED_CAP: Final = "polls_shared_in_flight"  # the read the cache can keep
OTHER_CAP: Final = "polls_other_in_flight"  # a token or a query: never the cache's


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
    """The cap this request counts against (module docstring), made on the first read (no await between the
    check and the set)."""
    # as the cache decides (security re-read NIT 1): `?&` is the read with no query, a key it keeps
    query = normal_query(bytes(request.scope.get("query_string", b"")), frozenset())
    storable = not has_authorization(request.scope) and query == b""
    name = SHARED_CAP if storable else OTHER_CAP
    cap = getattr(request.app.state, name, None)
    if cap is None:
        cap = InFlightCap(POLL_READS_MAX_IN_FLIGHT)
        setattr(request.app.state, name, cap)
    if not isinstance(cap, InFlightCap):
        raise RuntimeError(f"app.state.{name} is not an InFlightCap")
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
