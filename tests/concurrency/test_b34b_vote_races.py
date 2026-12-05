"""B34b criterion 2d and the spec's "a close against a vote", under concurrency, with the overlap forced as
`test_b34a_poll_races.py` forces it (a holder connection, the waits seen in `pg_locks`):

- **Two first votes by one player at once** (two keys): a holder's uncommitted vote for that player makes
  both requests pass every check and wait at the insert; the holder rolls back; one vote goes in, the other
  waits on it and inserts nothing (the primary key `(poll_id, user_id)`): one 201, one 409 `ALREADY_VOTED`,
  exactly one row, the 201's choice.
- **A vote meets an admin's close in flight:** the vote's plain read sees the poll open (the close isn't
  committed), then its `FOR SHARE` waits on the close's row lock; the close commits → 410 `POLL_CLOSED`, or
  rolls back → 201.
- **The same key while the first request runs:** 503 + `Retry-After: 1` at once (`lock_key_nowait`), nothing
  written; afterwards the key votes.

No clock is read here (B13a): the waits are counted in `pg_locks` by iterations, bounded on the server by the
2 s `lock_timeout`."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.modules.polls import repo
from app.shared.idempotency import IDEMPOTENCY_LOCK_NS, KEY_IN_PROGRESS
from tests._api import ApiRig
from tests._polls import open_new_poll, post_vote
from tests.concurrency.test_b34a_poll_races import _until_blocked, _until_waiting

pytestmark = pytest.mark.slow


async def _rows(api: ApiRig) -> list[tuple[str, str]]:
    async with api.engine.connect() as conn:
        rows = await conn.execute(text("SELECT option_id, user_id FROM poll_votes"))
        return [(str(o), str(u)) for o, u in rows]


async def test_two_first_votes_at_once_leave_one_row(api: ApiRig) -> None:
    poll = await open_new_poll(api)
    session = await api.consented_session()
    user_id = await api.user_id(session)
    options = [o["id"] for o in poll["options"]]
    async with api.engine.connect() as holder:
        trans = await holder.begin()
        await holder.execute(
            text("INSERT INTO poll_votes (poll_id, option_id, user_id) VALUES (:p, :o, :u)"),
            {"p": poll["id"], "o": options[2], "u": user_id},
        )
        both = [asyncio.create_task(post_vote(api, session, poll["id"], options[i])) for i in (0, 1)]
        await _until_waiting(api.engine, 2)  # both at their insert, behind the holder's row
        await trans.rollback()
    answers = await asyncio.gather(*both)
    assert sorted(r.status_code for r in answers) == [201, 409], [r.text for r in answers]
    (won,) = [r for r in answers if r.status_code == 201]
    (lost,) = [r for r in answers if r.status_code == 409]
    assert lost.json()["code"] == "ALREADY_VOTED"
    assert await _rows(api) == [(won.json()["choice"]["optionId"], str(user_id))]  # exactly one row
    assert won.json()["poll"]["totalVotes"] == 1


@pytest.mark.parametrize("outcome", ["commit", "rollback"])
async def test_a_vote_meets_a_close_in_flight(
    api: ApiRig, outcome: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The route's own `FOR SHARE` and its re-check after the lock decide (concurrency review MINOR 1): on a
    committed close the insert is never tried, so the 410 isn't the guard's backstop."""
    poll = await open_new_poll(api)
    session = await api.consented_session()
    option = poll["options"][0]["id"]
    inserts: list[uuid.UUID] = []
    insert_vote = repo.insert_vote

    async def spied(
        conn: AsyncConnection, poll_id: uuid.UUID, option_id: uuid.UUID, user_id: uuid.UUID
    ) -> bool:
        inserts.append(poll_id)
        return await insert_vote(conn, poll_id, option_id, user_id)

    monkeypatch.setattr(repo, "insert_vote", spied)
    async with api.engine.connect() as holder:
        trans = await holder.begin()
        await holder.execute(text("UPDATE polls SET status = 'CLOSED' WHERE id = :id"), {"id": poll["id"]})
        voting = asyncio.create_task(post_vote(api, session, poll["id"], option))
        await _until_blocked(api.engine, 1)  # past its plain read, waiting at `FOR SHARE`
        await (trans.commit() if outcome == "commit" else trans.rollback())
    resp = await voting
    if outcome == "commit":
        assert resp.status_code == 410 and resp.json()["code"] == "POLL_CLOSED", resp.text
        assert inserts == []  # refused by the re-check after the lock, before any insert
        assert await _rows(api) == []
    else:
        assert resp.status_code == 201, resp.text
        assert len(inserts) == 1 and len(await _rows(api)) == 1


async def test_a_repeat_while_the_first_runs_is_key_busy(api: ApiRig) -> None:
    poll = await open_new_poll(api)
    session = await api.consented_session()
    user_id = await api.user_id(session)
    option, key = poll["options"][1]["id"], uuid.uuid4()
    async with api.engine.connect() as holder:
        trans = await holder.begin()
        await holder.execute(  # the first request with the key, still running (`idempotency._lock_params`)
            text("SELECT pg_advisory_xact_lock(:ns, hashtext(:k))"),
            {"ns": IDEMPOTENCY_LOCK_NS, "k": f"user:{user_id}:{key}"},
        )
        busy = await post_vote(api, session, poll["id"], option, key)
        await trans.rollback()
    assert busy.status_code == 503 and busy.headers["retry-after"] == "1", busy.text
    assert busy.json()["detail"] == KEY_IN_PROGRESS
    assert await _rows(api) == []
    assert (await post_vote(api, session, poll["id"], option, key)).status_code == 201
