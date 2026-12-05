"""B34b `POST /polls/{pollId}/votes` and `GET /me`'s `openPollChoice` vs `contracts/openapi.yaml` beyond
path drift (B05's `check`): every answer the vote gives validates against the schema the contract declares for
its status, with an `ErrorCode` its description lists (201 and its replay, 401, 403 ×2, 404, 409, 410, 422,
429, 503); `GET /me` validates with a choice and without one."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared.idempotency import IDEMPOTENCY_LOCK_NS
from tests._api import ApiRig, start_api, stop_api
from tests._db import DbUrls
from tests._keys import KeySet
from tests._notify import set_user
from tests._polls import close_poll, create_poll, open_new_poll, post_vote
from tests.contract.test_b05_responses_match_contract import check

pytestmark = pytest.mark.slow
VOTE = "/polls/{pollId}/votes"


@pytest.fixture
async def limited(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    """The rig with a `/me/*` writes bucket of 4 (the consent and three votes), for the 429."""
    rig, lifespan = await start_api(
        app_engine, telebirr_keys, clean_db, redis_url, rate_limit_me_writes_count=4
    )
    try:
        yield rig
    finally:
        await stop_api(rig, lifespan)


async def test_b34b_answers_match_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    seen: set[str] = set()
    poll = await open_new_poll(api)
    option = poll["options"][0]["id"]
    session = await api.consented_session()
    check(contract, "GET", "/me", await api.client.get("/v1/me", headers=api.bearer(session)), seen)  # null
    key = uuid.uuid4()
    for _ in range(2):  # 201 and its replay
        check(contract, "POST", VOTE, await post_vote(api, session, poll["id"], option, key), seen)
    check(
        contract, "GET", "/me", await api.client.get("/v1/me", headers=api.bearer(session)), seen
    )  # a choice
    check(contract, "POST", VOTE, await post_vote(api, session, poll["id"], option), seen)  # 409
    draft = await create_poll(api, title="Another")
    other = draft["options"][0]["id"]
    voter = await api.consented_session("251911000502")
    check(contract, "POST", VOTE, await post_vote(api, voter, poll["id"], other), seen)  # 422, another poll's
    check(contract, "POST", VOTE, await post_vote(api, voter, draft["id"], other), seen)  # 404, a DRAFT
    check(contract, "POST", VOTE, await post_vote(api, None, poll["id"], option), seen)  # 401
    fresh = await api.login("251911000503")
    check(
        contract, "POST", VOTE, await post_vote(api, fresh, poll["id"], option), seen
    )  # 403 CONSENT_REQUIRED
    suspended = await api.consented_session("251911000504")
    await set_user(api.engine, await api.user_id(suspended), status="SUSPENDED")
    check(contract, "POST", VOTE, await post_vote(api, suspended, poll["id"], option), seen)  # 403 FORBIDDEN
    assert (await close_poll(api, poll["id"])).status_code == 200
    check(contract, "POST", VOTE, await post_vote(api, voter, poll["id"], option), seen)  # 410
    post = f"POST {VOTE}"
    assert seen >= {
        "GET /me 200",
        f"{post} 201",
        f"{post} 409 ALREADY_VOTED",
        f"{post} 422 VALIDATION",
        f"{post} 404 NOT_FOUND",
        f"{post} 401 UNAUTHENTICATED",
        f"{post} 403 CONSENT_REQUIRED",
        f"{post} 403 FORBIDDEN",
        f"{post} 410 POLL_CLOSED",
    }


async def test_b34b_busy_answers_match_contract(limited: ApiRig, contract: dict[str, Any]) -> None:
    """503 `KeyBusy` (the key held by a request still running) and 429 (over the `/me/*` writes bucket)."""
    seen: set[str] = set()
    api = limited
    poll = await open_new_poll(api)
    session = await api.consented_session()  # the bucket's first write
    user_id = await api.user_id(session)
    options = [o["id"] for o in poll["options"]]
    for option in options[:2]:  # 201, then 409
        check(contract, "POST", VOTE, await post_vote(api, session, poll["id"], option), seen)
    key = uuid.uuid4()
    async with api.engine.connect() as holder:
        trans = await holder.begin()
        await holder.execute(
            text("SELECT pg_advisory_xact_lock(:ns, hashtext(:k))"),
            {"ns": IDEMPOTENCY_LOCK_NS, "k": f"user:{user_id}:{key}"},
        )
        check(contract, "POST", VOTE, await post_vote(api, session, poll["id"], options[2], key), seen)  # 503
        await trans.rollback()
    check(contract, "POST", VOTE, await post_vote(api, session, poll["id"], options[2]), seen)  # 429
    assert {f"POST {VOTE} 503 INTERNAL", f"POST {VOTE} 429 RATE_LIMITED"} <= seen, seen
