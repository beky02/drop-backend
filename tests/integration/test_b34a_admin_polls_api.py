"""B34a criterion 4: admin makes, opens and closes a poll (ADMIN, OPS; one admin), every change audited with
no text; a second open poll is refused; an ended open poll is closed first; the results are totals per option.
Plus the body's rules (plan D7), the keys (replay, another body), the roles and the 404 / 409 / 422
answers."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.hashchain import iso_ms
from app.shared.db import snapshot
from tests._api import ApiRig
from tests._db import DbUrls
from tests._polls import (
    LABELS,
    close_poll,
    create_poll,
    end_poll,
    open_new_poll,
    open_poll,
    poll_body,
    votes,
)
from tools.admin_token import DEV_ADMIN_ID

pytestmark = pytest.mark.slow
PATH = "/v1/admin/polls"


async def _rows(api: ApiRig, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    async with snapshot(api.engine) as conn:
        return list((await conn.execute(text(sql), params or {})).all())


async def _audit(api: ApiRig) -> list[Any]:
    return await _rows(api, "SELECT action, entity, entity_id, actor_id, data FROM audit_log ORDER BY id")


async def _list(api: ApiRig, role: str = "OPS") -> Any:
    resp = await api.client.get(PATH, headers=api.admin_headers(role))
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_create_open_close_and_results(api: ApiRig) -> None:
    body = await poll_body(api)
    created = await api.client.post(PATH, json=body, headers=api.admin_headers("ADMIN"))
    assert created.status_code == 201, created.text
    poll = created.json()
    assert poll["status"] == "DRAFT" and poll["title"] == body["title"]
    assert (poll["opensAt"], poll["endsAt"]) == (body["opensAt"], body["endsAt"])
    assert poll["openedAt"] is None and poll["closedAt"] is None and poll["totalVotes"] == 0
    assert [(o["label"], o["votes"], o["percent"]) for o in poll["options"]] == [(lb, 0, 0) for lb in LABELS]
    uuid.UUID(poll["id"]) and all(uuid.UUID(o["id"]) for o in poll["options"])

    opened = await open_poll(api, poll["id"])
    assert opened.status_code == 200, opened.text
    assert opened.json()["status"] == "OPEN" and opened.json()["openedAt"] is not None
    await votes(api.engine, poll["id"], [3, 1, 0])
    (listed,) = await _list(api)
    assert listed["status"] == "OPEN" and listed["totalVotes"] == 4
    assert [(o["votes"], o["percent"]) for o in listed["options"]] == [(3, 75), (1, 25), (0, 0)]

    closed = await close_poll(api, poll["id"], role="ADMIN")
    assert closed.status_code == 200, closed.text
    out = closed.json()
    assert out["status"] == "CLOSED" and out["openedAt"] == opened.json()["openedAt"]
    assert out["openedAt"] <= out["closedAt"] < out["endsAt"]  # closed early, at the database clock
    assert out["totalVotes"] == 4  # the votes are kept
    (after,) = await _list(api)
    assert after == out


async def test_every_change_is_audited_without_text(api: ApiRig) -> None:
    poll = await create_poll(api, title="Secret-ish title", options=[{"label": "Alpha"}, {"label": "Beta"}])
    assert (await open_poll(api, poll["id"])).status_code == 200
    await votes(api.engine, poll["id"], [2, 1])
    assert (await close_poll(api, poll["id"])).status_code == 200
    rows = await _audit(api)
    assert [r.action for r in rows] == ["poll.created", "poll.opened", "poll.closed"]
    assert {(r.entity, str(r.entity_id), r.actor_id) for r in rows} == {("poll", poll["id"], DEV_ADMIN_ID)}
    created, opened, closed = (r.data for r in rows)
    assert created == {"optionCount": 2, "opensAt": poll["opensAt"], "endsAt": poll["endsAt"]}
    assert opened == {"opensAt": poll["opensAt"], "endsAt": poll["endsAt"]}
    assert set(closed) == {"closedAt", "totalVotes", "fromStatus", "ended"}
    assert closed["totalVotes"] == 3 and closed["fromStatus"] == "OPEN" and closed["ended"] is False
    text_seen = str([r.data for r in rows])
    assert "Secret" not in text_seen and "Alpha" not in text_seen and "Beta" not in text_seen


async def test_a_second_open_poll_is_refused(api: ApiRig) -> None:
    """Criterion 4b."""
    first = await open_new_poll(api)
    second = await create_poll(api)
    refused = await open_poll(api, second["id"])
    assert refused.status_code == 409 and refused.json()["code"] == "INVALID_STATE"
    assert "another poll is open" in refused.json()["detail"]
    assert [p["status"] for p in await _list(api)] == ["DRAFT", "OPEN"]  # newest first; nothing changed
    assert (await close_poll(api, first["id"])).status_code == 200
    assert (await open_poll(api, second["id"])).status_code == 200  # once the first is closed


async def test_open_closes_an_ended_poll_first(api: ApiRig, clean_db: DbUrls) -> None:
    """Plan D5: no job; an OPEN poll past its end reads CLOSED and doesn't block the next open, which closes
    it (at its end) and audits that."""
    first = await open_new_poll(api)
    await votes(api.engine, first["id"], [1, 1, 0])
    await end_poll(clean_db.admin, first["id"], await api.db_now())
    (shown,) = await _list(api)
    assert (
        shown["status"] == "CLOSED" and shown["closedAt"] == shown["endsAt"]
    )  # the database still says OPEN
    second = await create_poll(api)
    opened = await open_poll(api, second["id"])
    assert opened.status_code == 200, opened.text
    stored = await _rows(
        api, "SELECT status, closed_at = ends_at AS at_end FROM polls WHERE id = :id", {"id": first["id"]}
    )
    assert [tuple(r) for r in stored] == [("CLOSED", True)]
    actions = [(r.action, str(r.entity_id), r.data.get("ended")) for r in await _audit(api)]
    assert actions[-2:] == [("poll.closed", first["id"], True), ("poll.opened", second["id"], None)]
    closed_row = (await _audit(api))[-2].data
    assert closed_row["totalVotes"] == 2 and closed_row["fromStatus"] == "OPEN"


async def test_open_and_close_refusals(api: ApiRig, clean_db: DbUrls) -> None:
    poll = await create_poll(api)
    missing = await open_poll(api, str(uuid.uuid4()))
    assert missing.status_code == 404 and missing.json()["code"] == "NOT_FOUND"
    assert (await close_poll(api, str(uuid.uuid4()))).status_code == 404
    for bad in ("not-a-uuid", "1"):
        assert (await open_poll(api, bad)).status_code == 422
    assert (await open_poll(api, poll["id"])).status_code == 200
    again = await open_poll(api, poll["id"])
    assert again.status_code == 409 and again.json()["detail"] == "only a DRAFT poll can be opened"
    assert (await close_poll(api, poll["id"])).status_code == 200
    closed_again = await close_poll(api, poll["id"])
    assert closed_again.status_code == 409 and closed_again.json()["code"] == "INVALID_STATE"
    assert (await open_poll(api, poll["id"])).status_code == 409  # a CLOSED poll never opens again
    late = await create_poll(api)
    await end_poll(clean_db.admin, late["id"], await api.db_now())
    past = await open_poll(api, late["id"])
    assert past.status_code == 409 and "endsAt has passed" in past.json()["detail"]
    assert len(await _audit(api)) == 4  # 2 created, 1 opened, 1 closed: no refusal is audited


async def test_a_draft_is_set_aside(api: ApiRig) -> None:
    poll = await create_poll(api)
    closed = await close_poll(api, poll["id"])
    assert closed.status_code == 200
    assert closed.json()["status"] == "CLOSED" and closed.json()["openedAt"] is None
    assert (await _audit(api))[-1].data["fromStatus"] == "DRAFT"


async def test_open_and_close_replay_by_key(api: ApiRig) -> None:
    poll = await create_poll(api)
    key = uuid.uuid4()
    url = f"{PATH}/{poll['id']}/open"
    first = await api.client.post(url, headers=api.admin_headers(key=key))
    replayed = await api.client.post(url, headers=api.admin_headers(key=key))
    assert (first.status_code, replayed.status_code) == (200, 200)
    assert first.json() == replayed.json()
    other = await api.client.post(f"{PATH}/{poll['id']}/close", headers=api.admin_headers(key=key))
    assert other.status_code == 422  # the key's other request
    assert [r.action for r in await _audit(api)] == ["poll.created", "poll.opened"]


async def test_create_replays_by_key(api: ApiRig) -> None:
    body, key = await poll_body(api), uuid.uuid4()
    first = await api.client.post(PATH, json=body, headers=api.admin_headers(key=key))
    replayed = await api.client.post(PATH, json=body, headers=api.admin_headers(key=key))
    assert (first.status_code, replayed.status_code) == (201, 201) and first.json() == replayed.json()
    other = await api.client.post(PATH, json={**body, "title": "Other"}, headers=api.admin_headers(key=key))
    assert other.status_code == 422 and other.json()["code"] == "VALIDATION"
    assert len(await _list(api)) == 1
    assert len(await _audit(api)) == 1


@pytest.mark.parametrize(
    ("change", "loc"),
    [
        ({"options": [{"label": "Only one"}]}, ["body", "options"]),
        ({"options": [{"label": f"P{n}"} for n in range(7)]}, ["body", "options"]),
        ({"options": [{"label": "Galaxy"}, {"label": "GALAXY"}]}, ["body", "options"]),  # ignoring case
        ({"options": [{"label": "A"}, {"label": "B", "votes": 3}]}, ["body", "options", 1, "votes"]),
        ({"options": [{"label": "Call 0911234567"}, {"label": "B"}]}, ["body", "options", 0, "label"]),
        ({"options": [{"label": "shop.com deal"}, {"label": "B"}]}, ["body", "options", 0, "label"]),
        ({"options": [{"label": " padded"}, {"label": "B"}]}, ["body", "options", 0, "label"]),
        ({"options": [{"label": "two\nlines"}, {"label": "B"}]}, ["body", "options", 0, "label"]),
        ({"options": [{"label": "x" * 121}, {"label": "B"}]}, ["body", "options", 0, "label"]),
        ({"title": ""}, ["body", "title"]),
        ({"title": "Write to me@example.com"}, ["body", "title"]),
        ({"title": "ㅤ"}, ["body", "title"]),  # no letter or digit
        ({"status": "OPEN"}, ["body", "status"]),  # bodies are exact
        ({"endsAt": "tomorrow"}, ["body", "endsAt"]),
    ],
)
async def test_create_validates_the_body(api: ApiRig, change: dict[str, Any], loc: list[Any]) -> None:
    resp = await api.client.post(PATH, json=await poll_body(api, **change), headers=api.admin_headers())
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION", resp.text
    assert loc in [e["loc"] for e in resp.json()["errors"]], resp.json()["errors"]
    assert await _list(api) == []


async def test_create_checks_the_times(api: ApiRig) -> None:
    now = await api.db_now()
    cases = [
        (now, now),  # equal
        (now + timedelta(days=1), now),  # ends before it opens
        (now, now + timedelta(days=90, milliseconds=1)),  # over 90 days
        (now - timedelta(days=1), now - timedelta(seconds=1)),  # ended already, by the database clock
    ]
    for opens, ends in cases:
        body = await poll_body(api, opensAt=iso_ms(opens), endsAt=iso_ms(ends))
        resp = await api.client.post(PATH, json=body, headers=api.admin_headers())
        assert resp.status_code == 422, (opens, ends, resp.text)
        assert ["body", "endsAt"] in [e["loc"] for e in resp.json()["errors"]]
    fits = await poll_body(api, opensAt=iso_ms(now), endsAt=iso_ms(now + timedelta(days=90)))
    assert (await api.client.post(PATH, json=fits, headers=api.admin_headers())).status_code == 201
    in_the_past = await poll_body(api, opensAt=iso_ms(now - timedelta(days=30)))  # an opening may be past
    assert (await api.client.post(PATH, json=in_the_past, headers=api.admin_headers())).status_code == 201


async def test_times_are_kept_to_the_millisecond(api: ApiRig) -> None:
    now = await api.db_now()
    opens, ends = iso_ms(now - timedelta(hours=1)), iso_ms(now + timedelta(days=1))
    body = await poll_body(api, opensAt=opens[:-1] + "456Z", endsAt=ends[:-1] + "999+00:00")
    resp = await api.client.post(PATH, json=body, headers=api.admin_headers())
    assert resp.status_code == 201, resp.text
    assert (resp.json()["opensAt"], resp.json()["endsAt"]) == (opens, ends)  # floored, never rounded


@pytest.mark.parametrize("role", ["FINANCE", "SUPPORT", "COMPLIANCE"])
async def test_roles(api: ApiRig, role: str) -> None:
    poll = await create_poll(api)
    body = await poll_body(api)
    for resp in (
        await api.client.post(PATH, json=body, headers=api.admin_headers(role)),
        await open_poll(api, poll["id"], role=role),
        await close_poll(api, poll["id"], role=role),
        await api.client.get(PATH, headers=api.admin_headers(role)),
    ):
        assert resp.status_code == 403 and resp.json()["code"] == "FORBIDDEN"


async def test_no_admin_token_is_401(api: ApiRig) -> None:
    poll = await create_poll(api)
    session = await api.consented_session()
    for headers in ({}, api.write_headers(session)):  # a user's token never opens an admin route
        for resp in (
            await api.client.post(PATH, json=await poll_body(api), headers=headers),
            await api.client.post(f"{PATH}/{poll['id']}/open", headers=headers),
            await api.client.get(PATH, headers=headers),
        ):
            assert resp.status_code == 401 and resp.json()["code"] == "UNAUTHENTICATED"


async def test_the_list_is_the_20_newest(api: ApiRig) -> None:
    made = [(await create_poll(api, title=f"Poll {n}"))["id"] for n in range(21)]
    listed = await _list(api)
    assert [p["id"] for p in listed] == made[::-1][:20]
