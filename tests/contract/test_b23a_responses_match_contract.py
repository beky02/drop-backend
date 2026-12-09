"""B23a (contract 0.13.10) vs `contracts/openapi.yaml` beyond path drift, as the B05 file does: every answer
of `GET /winners` validates against the schema its status declares (200 with a mask and without, with sizes
and without, an empty page, a search; B37, 0.13.46: a chip's page, a later page, a stats row; 422; 503),
problem codes are the listed ones, and the page size is the contract's."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Any

import pytest

from app.modules.public_log import service
from app.shared.db import snapshot
from tests._api import ApiRig
from tests._claims import awarded_drop, superuser_sql
from tests._db import DbUrls
from tests._keys import KeySet
from tests._public_log import log_rig
from tests.contract.test_b05_responses_match_contract import check

WINNERS = "/winners"


def test_page_size_is_the_contract_s(contract: dict[str, Any]) -> None:
    page = contract["paths"][WINNERS]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert page["properties"]["items"]["maxItems"] == service.WINNERS_PAGE == 20
    params = {p["name"]: p["schema"] for p in contract["paths"][WINNERS]["get"]["parameters"]}
    assert params["cursor"]["maxLength"] == service.CURSOR_MAX_LEN
    assert params["q"]["maxLength"] == service.Q_MAX_LEN
    # B37: the chips' parameters and the first page's members
    assert params["category"] == {"$ref": "#/components/schemas/ProductCategory"}
    assert params["kind"]["enum"] == ["kit"]
    assert set(page["required"]) == {"items", "nextCursor", "stats", "filters"}
    assert page["properties"]["stats"]["properties"]["prizesWon"]["minimum"] == service.STATS_MIN_WINNERS


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


@pytest.mark.slow
async def test_b23a_bodies_match_contract(rig: ApiRig, clean_db: DbUrls, contract: dict[str, Any]) -> None:
    c, seen = rig.client, set[str]()
    app = getattr(c, "_transport").app  # noqa: B009 - the in-process app behind the test client
    app.state.winners_overview = service.OverviewCopy(ttl_s=0)  # B37: count on every read here
    check(contract, "GET", WINNERS, await c.get("/v1/winners"), seen)  # empty

    masked = await awarded_drop(rig, prefix="Masked", show_masked_phone=True)
    await awarded_drop(rig, prefix="Hidden")
    await superuser_sql(
        clean_db.admin,
        "UPDATE products SET image_small = :s, image_medium = :m "
        "WHERE id = (SELECT product_id FROM drops WHERE id = :d)",
        {
            "s": "https://cdn.drop.example/p/a-160.webp",
            "m": "https://cdn.drop.example/p/a-720.webp",
            "d": masked.drop_id,
        },
    )
    listed = await c.get("/v1/winners")
    check(contract, "GET", WINNERS, listed, seen)
    items = listed.json()["items"]
    assert len(items) == 2
    assert {i["winnerPhoneMask"] is None for i in items} == {True, False}
    assert {i["imageSmall"] is None for i in items} == {True, False}
    check(contract, "GET", WINNERS, await c.get("/v1/winners", params={"q": "galaxy"}), seen)

    # B37 (0.13.46): the chips' pages, a later page (stats and filters null) and a stats row (10 winners)
    await asyncio.gather(*(awarded_drop(rig, prefix=f"More{i}") for i in range(8)))
    first = await c.get("/v1/winners")
    check(contract, "GET", WINNERS, first, seen)
    assert first.json()["stats"]["prizesWon"] == 10 and first.json()["filters"] == [
        {"category": "PHONE", "count": 10}
    ]
    async with snapshot(rig.engine) as conn:
        cursor = (await service.winners(conn, limit=1))["nextCursor"]
    later = await c.get("/v1/winners", params={"cursor": cursor})
    check(contract, "GET", WINNERS, later, seen)
    assert (later.json()["stats"], later.json()["filters"]) == (None, None)
    for chip in ({"kind": "kit"}, {"category": "PHONE", "q": "more"}):
        check(contract, "GET", WINNERS, await c.get("/v1/winners", params=chip), seen)

    for params in ({"cursor": "garbage"}, {"q": "  "}, {"category": "PHONE", "kind": "kit"}):
        check(contract, "GET", WINNERS, await c.get("/v1/winners", params=params), seen)

    async with AsyncExitStack() as held:  # its own cap (security review MINOR 2), made by the reads above
        for _ in range(rig.settings.public_log_max_in_flight):
            await held.enter_async_context(app.state.winners_in_flight.slot())
        check(contract, "GET", WINNERS, await c.get("/v1/winners"), seen)

    assert seen == {
        "GET /winners 200",
        "GET /winners 422",
        "GET /winners 422 VALIDATION",
        "GET /winners 503",
        "GET /winners 503 INTERNAL",
    }
