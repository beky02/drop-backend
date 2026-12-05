"""B34b criterion 5 (`Me.openPollChoice`, plan D9): `GET /me` carries the caller's own vote in the poll
`GET /polls/current` shows (OPEN and inside its times by the database clock), else null: before a vote, with
no current poll, for a DRAFT, once the poll ends (its times moved as the superuser, never a real wait: B13a)
or is closed. Never another player's choice. One statement on the primary key `(poll_id, user_id)`
(EXPLAIN), at `GET /me`'s one database clock reading."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.modules.polls import repo
from app.shared.db import db_now_ms
from app.shared.ids import uuid7
from tests._api import ApiRig
from tests._db import DbUrls
from tests._polls import close_poll, create_poll, end_poll, move_times, open_new_poll, post_vote

pytestmark = pytest.mark.slow


async def _choice(api: ApiRig, session: dict[str, Any]) -> Any:
    return (await api.me(session))["openPollChoice"]


async def test_open_poll_choice(api: ApiRig, clean_db: DbUrls) -> None:
    voter, other = await api.consented_session(), await api.consented_session("251911000502")
    assert await _choice(api, voter) is None  # no poll at all
    draft = await create_poll(api)
    assert await _choice(api, voter) is None  # a DRAFT is never current
    poll = await open_new_poll(api, title="December's prize")
    assert await _choice(api, voter) is None  # before the vote
    option = poll["options"][2]["id"]
    voted = await post_vote(api, voter, poll["id"], option)
    assert voted.status_code == 201, voted.text
    mine = {"pollId": poll["id"], "optionId": option}
    assert await _choice(api, voter) == mine == voted.json()["choice"]
    assert await _choice(api, other) is None  # never another player's
    now = await api.db_now()
    await move_times(
        clean_db.admin, poll["id"], opens_at=now - timedelta(hours=1), ends_at=now + timedelta(hours=1)
    )
    assert await _choice(api, voter) == mine  # still current
    await end_poll(clean_db.admin, poll["id"], now)
    assert await _choice(api, voter) is None  # from its end on, by the database clock (no job)
    assert (await close_poll(api, poll["id"])).status_code == 200
    assert (await close_poll(api, draft["id"])).status_code == 200
    fresh = await open_new_poll(api, title="January's prize")
    assert await _choice(api, voter) is None  # a new poll: not voted in it yet
    assert (await post_vote(api, voter, fresh["id"], fresh["options"][0]["id"])).status_code == 201
    assert await _choice(api, voter) == {"pollId": fresh["id"], "optionId": fresh["options"][0]["id"]}
    assert (await close_poll(api, fresh["id"])).status_code == 200
    assert await _choice(api, voter) is None  # closed by staff


async def test_the_lookup_is_one_index_scan(api: ApiRig) -> None:
    """Plan D9: `/me`'s cost stays flat: the current poll through `polls_one_open`, the caller's vote through
    the primary key `(poll_id, user_id)` (sequential scans off: these test tables are tiny)."""
    await open_new_poll(api)
    async with api.engine.begin() as conn:
        await conn.execute(text("SET LOCAL enable_seqscan = off"))
        sql = text("EXPLAIN (FORMAT JSON) " + str(repo._OPEN_CHOICE.text))
        plan = (await conn.execute(sql, {"user": uuid7(), "now": await db_now_ms(conn)})).scalar_one()
    plan = json.loads(plan) if isinstance(plan, str) else plan
    nodes: list[tuple[str, str]] = []

    def walk(node: dict[str, Any]) -> None:
        nodes.append((node["Node Type"], node.get("Index Name", "")))
        for child in node.get("Plans", []):
            walk(child)

    walk(plan[0]["Plan"])
    indexes = {index for _, index in nodes if index}
    assert indexes == {"poll_votes_pkey", "polls_one_open"}, nodes  # the polls row maybe through a bitmap
    assert not any(kind == "Seq Scan" for kind, _ in nodes), nodes
