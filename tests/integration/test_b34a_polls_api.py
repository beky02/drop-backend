"""B34a criterion 1: `GET /polls/current` through the real route and database. It shows the open poll (its
options in order with their votes and shares adding to 100, `totalVotes`, `endsAt`) or `poll: null`; the same
body with or without a token, shared without one (`s-maxage=30`); from this process's cache within its N
(the cache's clock is the test's, moved by hand: B13a); the read's guards answer 503. Ended or not-yet-open
polls are made by moving their times (`tests/_polls.py`), never by waiting."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI

from app.core.hashchain import iso_ms
from app.shared.ratelimit import InFlightCap
from app.shared.shared_reads import SharedReadCache
from tests._api import ApiRig, start_api, stop_api
from tests._db import DbUrls
from tests._keys import KeySet
from tests._polls import LABELS, close_poll, create_poll, end_poll, move_times, open_new_poll, votes

pytestmark = pytest.mark.slow
PATH = "/v1/polls/current"


async def _current(api: ApiRig, headers: dict[str, str] | None = None) -> httpx.Response:
    resp = await api.client.get(PATH, headers=headers or {})
    assert resp.status_code == 200, resp.text
    return resp


async def _poll(api: ApiRig) -> Any:
    return (await _current(api)).json()["poll"]


async def test_current_is_null_without_a_current_poll(api: ApiRig, clean_db: DbUrls) -> None:
    assert (await _current(api)).json() == {"poll": None}  # none at all: still a 200
    draft = await create_poll(api)
    assert await _poll(api) is None  # a DRAFT is never shown
    opened = await open_new_poll(api)
    assert (await _poll(api))["id"] == opened["id"]
    now = await api.db_now()
    await move_times(
        clean_db.admin, opened["id"], opens_at=now + timedelta(hours=1), ends_at=now + timedelta(days=1)
    )
    assert await _poll(api) is None  # opened ahead of its time: not shown before `opensAt`
    await end_poll(clean_db.admin, opened["id"], now)
    assert await _poll(api) is None  # from `endsAt` on, by the database clock, with no job
    assert (await close_poll(api, opened["id"])).status_code == 200
    assert (await open_poll_ok(api, draft["id"]))["status"] == "OPEN"
    assert (await _poll(api))["id"] == draft["id"]
    assert (await close_poll(api, draft["id"])).status_code == 200
    assert await _poll(api) is None  # CLOSED


async def open_poll_ok(api: ApiRig, poll_id: str) -> Any:
    resp = await api.client.post(f"/v1/admin/polls/{poll_id}/open", headers=api.admin_headers())
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_current_shows_the_open_poll_with_its_totals(api: ApiRig) -> None:
    opened = await open_new_poll(api, title="December's prize")
    assert await _poll(api) == {
        "id": opened["id"],
        "title": "December's prize",
        "endsAt": opened["endsAt"],
        "totalVotes": 0,
        "options": [
            {"id": o["id"], "label": label, "votes": 0, "percent": 0}
            for o, label in zip(opened["options"], LABELS, strict=True)
        ],
    }
    await votes(api.engine, opened["id"], [1, 1, 1])  # 33.3 each: the earliest option takes the point
    poll = await _poll(api)
    assert poll["totalVotes"] == 3
    assert [(o["votes"], o["percent"]) for o in poll["options"]] == [(1, 34), (1, 33), (1, 33)]
    # 1 / 4 / 1 of 6: 16.7, 66.7, 16.7 → floors 16, 66, 16; two points left, equal remainders: the larger
    # count first, then the earlier option
    await votes(api.engine, opened["id"], [0, 3, 0])
    poll = await _poll(api)
    assert [o["label"] for o in poll["options"]] == list(LABELS)  # the poll's order, never by votes
    assert [(o["votes"], o["percent"]) for o in poll["options"]] == [(1, 17), (4, 67), (1, 16)]
    assert sum(o["percent"] for o in poll["options"]) == 100
    assert poll["totalVotes"] == 6


async def test_current_carries_nothing_personal(api: ApiRig) -> None:
    opened = await open_new_poll(api)
    await votes(api.engine, opened["id"], [2, 0, 1])
    body = (await _current(api)).text
    for word in ("user", "voter", "phone", "handle", "Mask"):
        assert word not in body


async def test_current_is_the_same_with_or_without_a_token(api: ApiRig) -> None:
    """Criterion 1c: the body is the same with any Authorization header (one that doesn't verify too); the
    headers say whether it may be shared (B31's rule: plan §8 reading 2)."""
    await open_new_poll(api)
    session = await api.consented_session()
    anonymous = await _current(api)
    assert anonymous.headers["cache-control"] == "public, max-age=0, s-maxage=30"
    assert anonymous.headers["vary"] == "Authorization, Origin"
    for headers in (api.bearer(session), {"Authorization": "Bearer not-a-token"}, api.admin_headers()):
        with_token = await _current(api, headers)
        assert with_token.json() == anonymous.json()
        assert with_token.headers["cache-control"] == "no-store"
        assert with_token.headers["vary"] == "Authorization, Origin"


async def test_a_poll_with_six_options_and_a_null_answer_are_shared(api: ApiRig) -> None:
    labels = [{"label": f"Prize {n}"} for n in range(1, 7)]
    await open_new_poll(api, options=labels)
    await votes(api.engine, (await _poll(api))["id"], [1, 1, 1, 1, 1, 1])
    assert [o["percent"] for o in (await _poll(api))["options"]] == [17, 17, 17, 17, 16, 16]


async def test_the_read_is_capped_per_process(api: ApiRig) -> None:
    """Plan D3: a token's read isn't served from the cache, so the route has `/winners`' cap: over it, 503 at
    once, nothing changed."""
    app = cast(Any, api.client._transport).app  # the ASGI app the rig drives
    cap = InFlightCap(1)
    app.state.polls_in_flight = cap
    async with cap.slot():
        busy = await api.client.get(PATH)
    assert busy.status_code == 503 and busy.json()["code"] == "INTERNAL"
    assert busy.headers["retry-after"] == "1" and busy.headers["cache-control"] == "no-store"
    assert (await api.client.get(PATH)).status_code == 200


# ------------------------------------------------------------------ the shared copy (cache on)
class Clock:
    def __init__(self) -> None:
        self.t = 1_000.0

    def __call__(self) -> float:
        return self.t


def _clock_of(app: FastAPI, clock: Clock) -> None:
    (cache,) = [m for m in app.user_middleware if cast(object, m.cls) is SharedReadCache]
    cache.kwargs["now"] = clock


@pytest.fixture
async def cached(
    app_engine: Any, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[tuple[ApiRig, Clock]]:
    clock = Clock()
    rig, lifespan = await start_api(
        app_engine,
        telebirr_keys,
        clean_db,
        redis_url,
        public_read_cache_bytes=1 << 20,
        app_hook=lambda app: _clock_of(app, clock),
    )
    try:
        yield rig, clock
    finally:
        await stop_api(rig, lifespan)


async def test_current_is_served_from_the_shared_copy(cached: tuple[ApiRig, Clock]) -> None:
    """Plan D2, D3: anonymous reads within 30 s are one database read; a token's read is never the copy."""
    api, clock = cached
    opened = await open_new_poll(api)
    first = await _current(api)
    assert first.json()["poll"]["totalVotes"] == 0 and "age" not in first.headers
    await votes(api.engine, opened["id"], [1, 0, 0])
    clock.t += 29
    again = await _current(api)
    assert again.json() == first.json() and again.headers["age"] == "29"  # the copy: the vote isn't in it
    assert again.headers["cache-control"] == "public, max-age=0, s-maxage=30"
    session = await api.consented_session()
    fresh = await _current(api, api.bearer(session))
    assert fresh.json()["poll"]["totalVotes"] == 1 and fresh.headers["cache-control"] == "no-store"
    clock.t += 1  # N has passed
    assert (await _current(api)).json()["poll"]["totalVotes"] == 1


async def test_a_null_answer_is_shared_too(cached: tuple[ApiRig, Clock]) -> None:
    api, clock = cached
    empty = await _current(api)
    assert empty.json() == {"poll": None}
    assert empty.headers["cache-control"] == "public, max-age=0, s-maxage=30"
    await open_new_poll(api)
    clock.t += 10
    assert (await _current(api)).json() == {"poll": None}  # up to 30 s old (the contract says so)
    clock.t += 20
    assert (await _current(api)).json()["poll"] is not None


async def test_end_time_is_iso_ms(api: ApiRig) -> None:
    now = await api.db_now()
    ends = now + timedelta(days=2, milliseconds=7)
    await open_new_poll(api, endsAt=iso_ms(ends))
    assert (await _poll(api))["endsAt"] == iso_ms(ends)
