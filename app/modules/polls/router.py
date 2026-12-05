"""`GET /polls/current` (B34a): the current poll, public and shared; `POST /polls/{pollId}/votes` (B34b): the
vote.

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

The vote (B34b plan D1–D8): a session (401; 403 `FORBIDDEN` for an account that isn't active) → the body and
the Idempotency-Key (FastAPI's 422) → the consent (`require_consent`, the handler's first line: a dependency
would run before the body; `tests/meta/test_write_routes_gated.py` lists the route in `CONSENT_IN_HANDLER`) →
the `/me/*` writes' rate limit, one bucket per user → one transaction: the key's lock without waiting (503 at
once for a same-key repeat), the replay, `service.vote` (its docstring: the order, the locks), the 201 stored.
The request hash names the poll (another poll with the key is 422). The totals' read after the insert runs
under a statement limit: its 57014 is a 503 + `Retry-After: 1` here (nothing has committed). Nothing is logged
or audited per vote: a voter's choice is only in their own answer, the stored replay and `poll_votes`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import DBAPIError

from app.modules.auth.interface import CurrentUserDep, require_consent
from app.modules.polls import service
from app.shared.db import engine_of, snapshot, sqlstate_of, tx
from app.shared.errors import ErrorCode, ProblemError
from app.shared.idempotency import IdempotencyKey, lock_key_nowait, replay, request_hash, store
from app.shared.json_body import JsonRoute
from app.shared.ratelimit import InFlightCap, enforce, limits_of
from app.shared.schemas import ApiInput, ApiModel, ApiUuid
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


class PollChoiceOut(ApiModel):
    """The contract's `PollChoice`: the caller's own vote (also `Me.openPollChoice`)."""

    poll_id: uuid.UUID
    option_id: uuid.UUID


class VoteIn(ApiInput):
    option_id: ApiUuid


class VoteOut(BaseModel):
    poll: PollOut
    choice: PollChoiceOut


PollIdPath = Annotated[uuid.UUID, Path(alias="pollId")]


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
        raise _busy() from None
    return JSONResponse({"poll": body})


def _busy() -> ProblemError:
    return ProblemError(ErrorCode.INTERNAL, 503, "busy, retry shortly", retry_after=1)


@router.post("/polls/{pollId}/votes", tags=["polls"], status_code=201, response_model=VoteOut)
async def post_vote(
    request: Request, poll_id: PollIdPath, body: VoteIn, key: IdempotencyKey, user: CurrentUserDep
) -> JSONResponse:
    require_consent(request, user)  # after the body and the key: the /me/* writes' order (plan D1)
    await enforce(request, limits_of(request).me_writes, str(user.user_id))  # before any tx (plan D3)
    req_hash = request_hash("POST", f"/polls/{poll_id}/votes", body.model_dump(mode="json", by_alias=True))
    try:
        async with tx(engine_of(request)) as conn:
            await lock_key_nowait(conn, user.user_id, key)  # before any row lock (B21e)
            stored = await replay(conn, user.user_id, key, req_hash)
            if stored is not None:
                return JSONResponse(stored.body, status_code=stored.status_code)
            out = service.vote_body(await service.vote(conn, poll_id, body.option_id, user.user_id))
            await store(conn, user.user_id, key, req_hash, 201, out)
    except DBAPIError as exc:
        if sqlstate_of(exc) != service.QUERY_CANCELED:  # the totals' statement limit (plan D7)
            raise
        raise _busy() from None
    return JSONResponse(out, status_code=201)
