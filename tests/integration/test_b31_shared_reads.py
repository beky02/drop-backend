"""B31 (contract 0.13.35, plan AC4, AC5): the shared reads through the real routes and database, with this
process's cache on. A shared (anonymous) body never carries a per-user field, a token request never gets the
shared body (either order), and a body that shows a winner's mask is never shared, so an opt-out hides it at
once. The cache's clock is the test's (`Clock`, moved by hand: B13a); the drops that end are closed by the
helpers' own short deadlines, as in the other public-log suites."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.shared.db import tx
from app.shared.shared_reads import SharedReadCache
from tests._api import ApiRig
from tests._bidders import Bidder
from tests._claims import awarded_drop
from tests._db import DbUrls
from tests._keys import KeySet
from tests._public_log import log_rig

pytestmark = pytest.mark.slow
MASK = re.compile(r"^\+251 [0-9]•• ••• •[0-9]{2}$")
OTHER_MSISDN = "251912345643"


class Clock:
    def __init__(self) -> None:
        self.t = 1_000.0

    def __call__(self) -> float:
        return self.t


@dataclass
class Shared:
    api: ApiRig
    clock: Clock

    async def get(self, url: str, token: str | None = None) -> httpx.Response:
        headers = {} if token is None else {"Authorization": f"Bearer {token}"}
        resp = await self.api.client.get(url, headers=headers)
        assert resp.status_code == 200, (url, resp.text)
        return resp


def _clock_of(app: FastAPI, clock: Clock) -> None:
    (cache,) = [m for m in app.user_middleware if cast(object, m.cls) is SharedReadCache]
    cache.kwargs["now"] = clock


@pytest.fixture
async def shared(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[Shared]:
    clock = Clock()
    async with log_rig(
        clean_db,
        telebirr_keys,
        redis_url,
        public_read_cache_bytes=1 << 20,
        app_hook=lambda app: _clock_of(app, clock),
    ) as api:
        yield Shared(api, clock)


def _shared(resp: httpx.Response, max_age: int, *, replay: bool) -> None:
    assert resp.headers["cache-control"] == f"public, max-age=0, s-maxage={max_age}"
    assert resp.headers["vary"] == "Authorization, Origin"
    assert ("age" in resp.headers) is replay


def _private(resp: httpx.Response) -> None:
    assert resp.headers["cache-control"] == "no-store" and "age" not in resp.headers
    assert resp.headers["vary"] == "Authorization, Origin"


def _registered(body: dict[str, Any], drop: uuid.UUID) -> Any:
    item = next(i for i in body["items"] if i["id"] == str(drop)) if "items" in body else body
    return item.get("isRegistered")


def _as(bidder: Bidder) -> str:
    return bidder.token


async def _opt(api: ApiRig, user: uuid.UUID, show: bool) -> None:
    async with tx(api.engine) as conn:
        await conn.execute(
            text("UPDATE users SET show_masked_phone = :s WHERE id = :u"), {"s": show, "u": user}
        )


# ------------------------------------------------------------------ AC5: the drop reads and isRegistered
async def test_drop_reads_never_share_is_registered(shared: Shared) -> None:
    api = shared.api
    drop = await api.scheduled_drop(entry_fee_santim=0)
    session = await api.consented_session()
    joined = await api.client.post(f"/v1/drops/{drop}/registrations", headers=api.write_headers(session))
    assert joined.status_code == 201, joined.text
    token = str(session["accessToken"])
    code = (await shared.get(f"/v1/drops/{drop}", token)).json()["code"]
    for url in (f"/v1/drops/{drop}", "/v1/drops?status=upcoming", f"/v1/drops/by-code/{code}"):
        first_token = await shared.get(url, token)  # a token first: nothing is stored
        _private(first_token)
        assert _registered(first_token.json(), drop) is True, url
        anonymous = await shared.get(url)
        _shared(anonymous, 5, replay=False)
        assert _registered(anonymous.json(), drop) is None, url
        replay = await shared.get(url)
        _shared(replay, 5, replay=True)
        assert replay.json() == anonymous.json(), url
        again = await shared.get(url, token)  # the cache never answers a token
        _private(again)
        assert _registered(again.json(), drop) is True, url


async def test_a_shared_drop_read_is_one_read_per_n_seconds(shared: Shared) -> None:
    """The saving and its price: a join shows in the shared answer after N (5 s), at once with a token."""
    api = shared.api
    drop = await api.scheduled_drop(entry_fee_santim=0)
    first = await api.consented_session()
    await api.client.post(f"/v1/drops/{drop}/registrations", headers=api.write_headers(first))
    assert (await shared.get(f"/v1/drops/{drop}")).json()["registeredCount"] == 1
    other = await api.consented_session(OTHER_MSISDN)
    joined = await api.client.post(f"/v1/drops/{drop}/registrations", headers=api.write_headers(other))
    assert joined.status_code == 201, joined.text
    shared.clock.t = 1_004.9
    assert (await shared.get(f"/v1/drops/{drop}")).json()["registeredCount"] == 1  # up to N old
    assert (await shared.get(f"/v1/drops/{drop}", str(other["accessToken"]))).json()["registeredCount"] == 2
    shared.clock.t = 1_005.0  # N after the first read
    fresh = await shared.get(f"/v1/drops/{drop}")
    assert fresh.json()["registeredCount"] == 2
    _shared(fresh, 5, replay=False)


# ------------------------------------------------------------------ AC5: the result and mine
async def test_result_never_shares_mine(shared: Shared) -> None:
    won = await awarded_drop(shared.api)
    url = f"/v1/drops/{won.drop_id}/result"
    winner = await shared.get(url, _as(won.winner))
    _private(winner)
    assert winner.json()["mine"]["won"] is True
    anonymous = await shared.get(url)
    _shared(anonymous, 30, replay=False)
    assert anonymous.json()["mine"] is None and anonymous.json()["refundedSantim"] is None
    assert anonymous.json()["winnerPhoneMask"] is None
    replay = await shared.get(url)
    _shared(replay, 30, replay=True)
    assert replay.json() == anonymous.json()
    loser = await shared.get(url, _as(won.losers[0]))
    _private(loser)
    assert loser.json()["mine"]["won"] is False
    assert (await shared.get(url, _as(won.winner))).json()["mine"]["won"] is True


# ------------------------------------------------------------------ AC4: a mask is never shared
async def test_a_mask_is_never_shared(shared: Shared) -> None:
    won = await awarded_drop(shared.api, show_masked_phone=True)
    result = f"/v1/drops/{won.drop_id}/result"
    for _ in range(2):  # not shared, so never stored: each read is the database's
        masked = await shared.get(result)
        _private(masked)
        assert MASK.match(masked.json()["winnerPhoneMask"])
        page = await shared.get("/v1/winners")
        _private(page)
        assert MASK.match(page.json()["items"][0]["winnerPhoneMask"])
    await _opt(shared.api, won.winner.user_id, False)
    for _ in range(2):  # at once; and for N after a body it couldn't share, the key reads straight through
        hidden = await shared.get(result)
        _shared(hidden, 30, replay=False)
        assert hidden.json()["winnerPhoneMask"] is None
        page = await shared.get("/v1/winners")
        _shared(page, 10, replay=False)
        assert page.json()["items"][0]["winnerPhoneMask"] is None
    shared.clock.t = 1_030.0  # both marks are over: shared and kept again
    for replay in (False, True):
        _shared(await shared.get(result), 30, replay=replay)
        _shared(await shared.get("/v1/winners"), 10, replay=replay)
    await _opt(shared.api, won.winner.user_id, True)  # an opt-in may wait up to N
    assert (await shared.get(result)).json()["winnerPhoneMask"] is None
    assert (await shared.get("/v1/winners")).json()["items"][0]["winnerPhoneMask"] is None
    shared.clock.t = 1_060.0
    shown = await shared.get(result)
    _private(shown)
    assert MASK.match(shown.json()["winnerPhoneMask"])
    shown_page = await shared.get("/v1/winners")
    _private(shown_page)
    assert MASK.match(shown_page.json()["items"][0]["winnerPhoneMask"])
