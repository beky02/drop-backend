"""B34b criteria 2 (the race is in `tests/concurrency/test_b34b_vote_races.py`), 3 and 5's privacy half:
`POST /polls/{pollId}/votes` through the real route and database.

One vote per player per poll, never changed: 201 `{poll, choice}` (the poll as `GET /polls/current` shows it,
`no-store`); a second vote 409 `ALREADY_VOTED`; a replay the stored 201; the key with another request 422; a
poll players never saw 404; a poll staff closed, or one past its `ends_at` by the database clock, 410
`POLL_CLOSED` (the poll's times moved as the superuser: `tests/_polls.py`, never a real wait, B13a), also when
only the vote guard sees the end (the route's clock read made to lag); another poll's option 422; the order of
checks (session → body and key → consent → rate limit, plan D1); the totals' statement limit → 503; nothing
logged or audited that names a choice."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.modules.polls import repo, service
from app.shared.logging import configure_logging, get_logger
from tests._api import ApiRig
from tests._db import DbUrls
from tests._notify import set_user
from tests._polls import close_poll, create_poll, end_poll, move_times, open_new_poll, post_vote, votes

pytestmark = pytest.mark.slow


async def _rows(api: ApiRig) -> list[tuple[str, str, str]]:
    async with api.engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT poll_id, option_id, user_id FROM poll_votes ORDER BY created_at")
        )
        return [(str(p), str(o), str(u)) for p, o, u in rows]


async def _count(api: ApiRig, sql: str) -> int:
    async with api.engine.connect() as conn:
        return int((await conn.execute(text(sql))).scalar_one())


async def _current(api: ApiRig, session: dict[str, Any] | None = None) -> Any:
    headers = {} if session is None else api.bearer(session)
    resp = await api.client.get("/v1/polls/current", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["poll"]


def _problem(resp: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert resp.status_code == status, resp.text
    body: dict[str, Any] = resp.json()
    assert body["code"] == code, body
    assert resp.headers["content-type"].startswith("application/problem+json")
    return body


def _option(poll: dict[str, Any], i: int) -> str:
    return str(poll["options"][i]["id"])


# ------------------------------------------------------------------ the 201
async def test_a_vote_answers_the_poll_and_the_choice(api: ApiRig) -> None:
    poll = await open_new_poll(api)
    await votes(api.engine, poll["id"], [1, 0, 0])
    session = await api.consented_session()
    resp = await post_vote(api, session, poll["id"], _option(poll, 1))
    assert resp.status_code == 201, resp.text
    assert resp.headers["cache-control"] == "no-store"  # the voter's own answer, never shared
    body = resp.json()
    assert body["choice"] == {"pollId": poll["id"], "optionId": _option(poll, 1)}
    assert body["poll"] == await _current(api, session)  # as the public read shows it, with the vote counted
    assert body["poll"]["totalVotes"] == 2
    assert [(o["votes"], o["percent"]) for o in body["poll"]["options"]] == [(1, 50), (1, 50), (0, 0)]
    user_id = str(await api.user_id(session))
    assert (poll["id"], _option(poll, 1), user_id) in await _rows(api)
    assert await _count(api, "SELECT count(*) FROM idempotency_keys WHERE status_code = 201") == 1  # stored


async def test_a_second_vote_is_already_voted(api: ApiRig) -> None:
    poll = await open_new_poll(api)
    session = await api.consented_session()
    first = await post_vote(api, session, poll["id"], _option(poll, 0))
    assert first.status_code == 201, first.text
    before, keys = await _rows(api), await _count(api, "SELECT count(*) FROM idempotency_keys")
    for option in (0, 2):  # the same option and another, each with a new key
        refused = _problem(
            await post_vote(api, session, poll["id"], _option(poll, option)), 409, "ALREADY_VOTED"
        )
        assert "already voted" in refused["detail"]
    assert await _rows(api) == before  # the choice unchanged
    assert await _count(api, "SELECT count(*) FROM idempotency_keys") == keys  # an error is never stored
    assert (await _current(api))["totalVotes"] == 1


async def test_a_replay_returns_the_stored_answer(api: ApiRig) -> None:
    poll = await open_new_poll(api)
    session = await api.consented_session()
    key = uuid.uuid4()
    first = await post_vote(api, session, poll["id"], _option(poll, 0), key)
    assert first.status_code == 201, first.text
    await votes(api.engine, poll["id"], [0, 2, 1])  # the totals move on
    again = await post_vote(api, session, poll["id"], _option(poll, 0), key)
    assert again.status_code == 201, again.text
    assert again.json() == first.json()  # the stored answer, its totals as they were then
    assert len(await _rows(api)) == 4


async def test_the_key_with_another_request_is_422(api: ApiRig) -> None:
    poll = await open_new_poll(api)
    session = await api.consented_session()
    key = uuid.uuid4()
    first = await post_vote(api, session, poll["id"], _option(poll, 0), key)
    assert first.status_code == 201, first.text
    _problem(
        await post_vote(api, session, poll["id"], _option(poll, 1), key), 422, "VALIDATION"
    )  # another option
    assert (await close_poll(api, poll["id"])).status_code == 200
    replayed = await post_vote(api, session, poll["id"], _option(poll, 0), key)
    assert replayed.status_code == 201 and replayed.json() == first.json()  # the replay before the 410
    other = await open_new_poll(api, title="January's prize")
    _problem(
        await post_vote(api, session, other["id"], _option(other, 0), key), 422, "VALIDATION"
    )  # another poll
    assert len(await _rows(api)) == 1


# ------------------------------------------------------------------ 410 by the database clock
async def test_a_vote_after_the_end_is_poll_closed(api: ApiRig, clean_db: DbUrls) -> None:
    """The poll's end moved into the past (as the superuser, past `guard_poll`): 410 for a new voter and
    for one who voted (a repeat after the end is 410, not 409), and without waiting on the poll's row: an
    admin's close held in flight doesn't delay it (the plain read decides before any lock, B34a concurrency
    MINOR 2)."""
    poll = await open_new_poll(api)
    voter, late = await api.consented_session(), await api.consented_session("251911000502")
    assert (await post_vote(api, voter, poll["id"], _option(poll, 0))).status_code == 201
    await end_poll(clean_db.admin, poll["id"], await api.db_now())
    async with api.engine.connect() as holder:
        trans = await holder.begin()
        await holder.execute(text("SELECT 1 FROM polls WHERE id = :id FOR UPDATE"), {"id": poll["id"]})
        closed = _problem(await post_vote(api, late, poll["id"], _option(poll, 1)), 410, "POLL_CLOSED")
        _problem(await post_vote(api, voter, poll["id"], _option(poll, 2)), 410, "POLL_CLOSED")
        await trans.rollback()
    assert closed["detail"] == "voting in this poll has ended"
    assert len(await _rows(api)) == 1


async def test_a_vote_on_a_closed_poll_is_poll_closed(api: ApiRig) -> None:
    poll = await open_new_poll(api)
    assert (await close_poll(api, poll["id"])).status_code == 200  # closed early by staff
    session = await api.consented_session()
    _problem(await post_vote(api, session, poll["id"], _option(poll, 0)), 410, "POLL_CLOSED")
    assert await _rows(api) == []


async def test_the_guard_s_refusal_is_poll_closed(
    api: ApiRig, clean_db: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plan D6 (B34a concurrency MINOR 4): the route's clock reads say "open" (made to lag the database's),
    while the poll's end has passed by the real clock. The insert goes ahead and `guard_poll_vote` refuses it
    (55000, a `DBAPIError`): the answer is 410, never a 500, and nothing is kept; for a player who voted
    before the end too (the guard runs before the conflict check: 410, not 409; concurrency review NIT 2)."""
    poll = await open_new_poll(api)
    voter = await api.consented_session("251911000502")
    assert (await post_vote(api, voter, poll["id"], _option(poll, 1))).status_code == 201  # while open
    now = await api.db_now()
    await end_poll(clean_db.admin, poll["id"], now)  # opened an hour ago, ended a minute ago

    async def lagging(conn: AsyncConnection) -> datetime:
        return now - timedelta(minutes=2)  # inside its times

    inserts: list[uuid.UUID] = []
    insert_vote = repo.insert_vote

    async def spied(
        conn: AsyncConnection, poll_id: uuid.UUID, option_id: uuid.UUID, user_id: uuid.UUID
    ) -> bool:
        inserts.append(poll_id)
        return await insert_vote(conn, poll_id, option_id, user_id)

    monkeypatch.setattr(service, "db_now_ms", lagging)
    monkeypatch.setattr(repo, "insert_vote", spied)
    session = await api.consented_session()
    _problem(await post_vote(api, session, poll["id"], _option(poll, 0)), 410, "POLL_CLOSED")
    _problem(await post_vote(api, voter, poll["id"], _option(poll, 2)), 410, "POLL_CLOSED")  # not 409
    assert [str(p) for p in inserts] == [poll["id"]] * 2  # the guard, not the route's check, refused both
    assert len(await _rows(api)) == 1  # the voter's first vote only
    assert await _count(api, "SELECT count(*) FROM idempotency_keys WHERE status_code = 201") == 1


# ------------------------------------------------------------------ 404 and 422
async def test_polls_players_never_saw_are_not_found(api: ApiRig, clean_db: DbUrls) -> None:
    session = await api.consented_session()
    draft = await create_poll(api)
    set_aside = await create_poll(api, title="Set aside")
    assert (await close_poll(api, set_aside["id"])).status_code == 200  # a DRAFT closed without opening
    early = await open_new_poll(api, title="Opened early")
    now = await api.db_now()
    await move_times(
        clean_db.admin, early["id"], opens_at=now + timedelta(hours=1), ends_at=now + timedelta(days=1)
    )
    for poll_id, option in [
        (str(uuid.uuid4()), str(uuid.uuid4())),  # unknown
        (draft["id"], _option(draft, 0)),
        (set_aside["id"], _option(set_aside, 0)),
        (early["id"], _option(early, 0)),  # opened ahead of its `opensAt`: not shown yet
    ]:
        body = _problem(await post_vote(api, session, poll_id, option), 404, "NOT_FOUND")
        assert body["detail"] == "no such poll"
    _problem(await post_vote(api, session, "x", uuid.uuid4()), 422, "VALIDATION")  # not a UUID
    assert await _rows(api) == []


async def test_an_option_of_another_poll_is_422(api: ApiRig) -> None:
    other = await create_poll(api, title="Another")
    poll = await open_new_poll(api)
    session = await api.consented_session()
    for option in (_option(other, 0), str(uuid.uuid4())):
        body = _problem(await post_vote(api, session, poll["id"], option), 422, "VALIDATION")
        assert body["errors"] == [
            {"loc": ["body", "optionId"], "msg": "this option isn't one of the poll's", "type": "poll.option"}
        ]
    assert await _rows(api) == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"optionId": "x"},
        {"optionId": None},
        {"optionId": 1},
        {"option_id": "00000000-0000-4000-8000-000000000001"},
        {"optionId": "00000000-0000-4000-8000-000000000001", "extra": 1},
        {"optionId": "000000000000400080000000000000001"},  # unhyphenated
    ],
)
async def test_bodies_are_exact(api: ApiRig, body: dict[str, Any]) -> None:
    poll = await open_new_poll(api)
    session = await api.consented_session()
    resp = await api.client.post(
        f"/v1/polls/{poll['id']}/votes", json=body, headers=api.write_headers(session)
    )
    _problem(resp, 422, "VALIDATION")
    assert await _rows(api) == []


async def test_the_idempotency_key_is_required(api: ApiRig) -> None:
    poll = await open_new_poll(api)
    session = await api.consented_session()
    url, body = f"/v1/polls/{poll['id']}/votes", {"optionId": _option(poll, 0)}
    for headers in (api.bearer(session), {**api.bearer(session), "Idempotency-Key": "not-a-uuid"}):
        _problem(await api.client.post(url, json=body, headers=headers), 422, "VALIDATION")
    assert await _rows(api) == []


# ------------------------------------------------------------------ criterion 3 and the order of checks
async def test_consent_and_the_order_of_checks(api: ApiRig) -> None:
    """Plan D1: the session, then the body and the key (422 with or without the consent), then the consent
    (403 `CONSENT_REQUIRED`), then the rate limit. Nothing is written by a refusal."""
    poll = await open_new_poll(api)
    session = await api.login()  # signed in, the rules not accepted yet
    url = f"/v1/polls/{poll['id']}/votes"
    _problem(await post_vote(api, session, poll["id"], _option(poll, 0)), 403, "CONSENT_REQUIRED")
    bad_body = await api.client.post(url, json={"optionId": "x"}, headers=api.write_headers(session))
    _problem(bad_body, 422, "VALIDATION")  # the body before the consent
    no_key = await api.client.post(url, json={"optionId": _option(poll, 0)}, headers=api.bearer(session))
    _problem(no_key, 422, "VALIDATION")  # the key before the consent
    assert await _rows(api) == []
    await api.consent(session)
    assert (await post_vote(api, session, poll["id"], _option(poll, 0))).status_code == 201


async def test_guests_and_inactive_accounts(api: ApiRig) -> None:
    poll = await open_new_poll(api)
    url = f"/v1/polls/{poll['id']}/votes"
    _problem(await post_vote(api, None, poll["id"], _option(poll, 0)), 401, "UNAUTHENTICATED")  # a guest
    guest_bad_body = await api.client.post(url, json={"x": 1}, headers={"Idempotency-Key": str(uuid.uuid4())})
    _problem(guest_bad_body, 401, "UNAUTHENTICATED")  # the session first
    junk = {"Authorization": "Bearer junk", "Idempotency-Key": str(uuid.uuid4())}
    _problem(
        await api.client.post(url, json={"optionId": _option(poll, 0)}, headers=junk), 401, "UNAUTHENTICATED"
    )
    for n, status in enumerate(("SUSPENDED", "CLOSED")):
        session = await api.consented_session(f"25191100060{n}")
        await set_user(api.engine, await api.user_id(session), status=status)
        _problem(await post_vote(api, session, poll["id"], _option(poll, 0)), 403, "FORBIDDEN")
    assert await _rows(api) == []


# ------------------------------------------------------------------ the totals' read
async def test_a_slow_answer_read_is_busy(api: ApiRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan D7: the totals' read after the insert runs under a statement limit, set only after the insert (so
    it never caps the insert's lock wait: concurrency review NIT 1); over it (57014) the answer is 503 +
    `Retry-After: 1` and nothing is kept (the vote rolls back with it). A retry with the key votes."""
    poll = await open_new_poll(api)
    session = await api.consented_session()
    options, insert_vote, limit_statements = repo.options, repo.insert_vote, repo.limit_statements
    calls: list[str] = []

    async def slow(conn: AsyncConnection, poll_ids: Any) -> Any:
        await conn.execute(text("SELECT pg_sleep(0.5)"))  # cancelled by the 1 ms limit
        return await options(conn, poll_ids)

    async def inserting(conn: AsyncConnection, *args: Any) -> bool:
        calls.append("insert_vote")
        return await insert_vote(conn, *args)

    async def limiting(conn: AsyncConnection, timeout_ms: int) -> None:
        calls.append("limit_statements")
        await limit_statements(conn, timeout_ms)

    monkeypatch.setattr(service, "VOTE_READ_TIMEOUT_MS", 1)
    monkeypatch.setattr(repo, "options", slow)
    monkeypatch.setattr(repo, "insert_vote", inserting)
    monkeypatch.setattr(repo, "limit_statements", limiting)
    key = uuid.uuid4()
    resp = await post_vote(api, session, poll["id"], _option(poll, 0), key)
    assert _problem(resp, 503, "INTERNAL")["detail"] == "busy, retry shortly"
    assert resp.headers["retry-after"] == "1"
    assert calls == ["insert_vote", "limit_statements"]  # the limit only after the insert
    assert await _rows(api) == []
    assert await _count(api, "SELECT count(*) FROM idempotency_keys WHERE status_code = 201") == 0
    monkeypatch.undo()
    retried = await post_vote(api, session, poll["id"], _option(poll, 0), key)
    assert retried.status_code == 201, retried.text


# ------------------------------------------------------------------ criterion 5: privacy
async def test_no_log_line_or_audit_row_names_the_choice(
    api: ApiRig, clean_db: DbUrls, capsys: pytest.CaptureFixture[str]
) -> None:
    """B34's §6: a vote, its replay, a second vote, a 410 and a 422 log nothing that names an option (its id
    or label), and write no audit row. Only the voter's own answer carries the choice."""
    poll = await open_new_poll(api)
    session = await api.consented_session()
    audit_before = await _count(api, "SELECT count(*) FROM audit_log")
    configure_logging("DEBUG", json=True)
    capsys.readouterr()
    get_logger("test").debug("flow_start")
    key = uuid.uuid4()
    for _ in range(2):  # the vote and its replay
        assert (await post_vote(api, session, poll["id"], _option(poll, 1), key)).status_code == 201
    assert (await post_vote(api, session, poll["id"], _option(poll, 2))).status_code == 409
    assert (await post_vote(api, session, poll["id"], str(uuid.uuid4()))).status_code == 422
    await api.me(session)
    await end_poll(clean_db.admin, poll["id"], await api.db_now())
    assert (await post_vote(api, session, poll["id"], _option(poll, 0))).status_code == 410
    get_logger("test").debug("flow_end")
    out = capsys.readouterr().out
    structlog.reset_defaults()
    assert '"event": "flow_end"' in out
    for option in poll["options"]:
        assert option["id"] not in out, "an option id reached the logs"
        assert option["label"] not in out, "an option label reached the logs"
    assert "optionId" not in out
    assert await _count(api, "SELECT count(*) FROM audit_log") == audit_before  # no audit row per vote
