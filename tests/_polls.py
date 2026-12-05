"""B34a helpers: polls made through the admin API or straight in the database, votes as rows, and moving a
poll's times as the container's superuser. B34b: `post_vote`, a vote through the route.

`guard_poll` refuses any change to a poll's times, even by the owner, and `guard_poll_vote` refuses a vote
outside them: a test that needs an ended or not-yet-open poll moves its times with
`session_replication_role = replica` (the cleanup's own way past the guards), never by waiting on a real clock
(B13a)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.core.hashchain import iso_ms
from app.shared.ids import uuid7
from tests._api import ApiRig
from tests._db import insert_user

LABELS = ("Galaxy A17 128 GB", "43-inch Smart TV", "Air fryer")


async def poll_body(api: ApiRig, **overrides: Any) -> dict[str, Any]:
    """A valid `AdminPollCreate` on the database clock: open from a minute ago for a day."""
    now = await api.db_now()
    body: dict[str, Any] = {
        "title": "December's prize",
        "opensAt": iso_ms(now - timedelta(minutes=1)),
        "endsAt": iso_ms(now + timedelta(days=1)),
        "options": [{"label": label} for label in LABELS],
    }
    body.update(overrides)
    return body


async def create_poll(api: ApiRig, **overrides: Any) -> dict[str, Any]:
    resp = await api.client.post(
        "/v1/admin/polls", json=await poll_body(api, **overrides), headers=api.admin_headers()
    )
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def open_poll(api: ApiRig, poll_id: str, role: str = "OPS") -> Any:
    return await api.client.post(f"/v1/admin/polls/{poll_id}/open", headers=api.admin_headers(role))


async def close_poll(api: ApiRig, poll_id: str, role: str = "OPS") -> Any:
    return await api.client.post(f"/v1/admin/polls/{poll_id}/close", headers=api.admin_headers(role))


async def open_new_poll(api: ApiRig, **overrides: Any) -> dict[str, Any]:
    poll = await create_poll(api, **overrides)
    resp = await open_poll(api, poll["id"])
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def insert_poll(
    conn: AsyncConnection,
    *,
    labels: tuple[str, ...] = LABELS,
    opens_in: timedelta = timedelta(minutes=-1),
    ends_in: timedelta = timedelta(days=1),
    title: str = "A poll",
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    """A DRAFT straight in the database (as the app role), times from one database clock reading (two
    readings could straddle a millisecond: concurrency review MINOR 5)."""
    poll_id = uuid7()
    await conn.execute(
        text(
            "WITH c AS MATERIALIZED (SELECT date_trunc('milliseconds', clock_timestamp()) AS now) "
            "INSERT INTO polls (id, title, opens_at, ends_at, created_by) "
            "SELECT :id, :t, c.now + :o, c.now + :e, :by FROM c"
        ),
        {"id": poll_id, "t": title, "o": opens_in, "e": ends_in, "by": uuid7()},
    )
    options = []
    for position, label in enumerate(labels, start=1):
        option_id = uuid7()
        await conn.execute(
            text("INSERT INTO poll_options (id, poll_id, label, position) VALUES (:id, :p, :l, :n)"),
            {"id": option_id, "p": poll_id, "l": label, "n": position},
        )
        options.append(option_id)
    return poll_id, options


async def vote(conn: AsyncConnection, poll_id: uuid.UUID | str, option_id: uuid.UUID | str) -> str:
    """A new player's vote as a row (`post_vote` goes through the route). Returns the voter's id."""
    user_id = await insert_user(conn)
    await conn.execute(
        text("INSERT INTO poll_votes (poll_id, option_id, user_id) VALUES (:p, :o, :u)"),
        {"p": poll_id, "o": option_id, "u": user_id},
    )
    return user_id


async def votes(engine: AsyncEngine, poll_id: str, counts: list[int]) -> None:
    """`counts[i]` new players vote for the poll's option i (as `GET /admin/polls` orders them)."""
    async with engine.begin() as conn:
        option_ids = (
            await conn.execute(
                text("SELECT id FROM poll_options WHERE poll_id = :p ORDER BY position"), {"p": poll_id}
            )
        ).scalars()
        for option_id, n in zip(list(option_ids), counts, strict=True):
            for _ in range(n):
                await vote(conn, poll_id, option_id)


async def move_times(
    admin_url: str, poll_id: uuid.UUID | str, *, opens_at: datetime, ends_at: datetime
) -> None:
    """Set a poll's times past `guard_poll` (the superuser, replica mode): an ended or not-yet-open poll."""
    engine = create_async_engine(admin_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            await conn.execute(
                text("UPDATE polls SET opens_at = :o, ends_at = :e WHERE id = :id"),
                {"o": opens_at, "e": ends_at, "id": poll_id},
            )
    finally:
        await engine.dispose()


async def end_poll(admin_url: str, poll_id: uuid.UUID | str, now: datetime) -> None:
    """The poll's end passed a minute ago (it opened an hour before)."""
    await move_times(
        admin_url, poll_id, opens_at=now - timedelta(hours=1), ends_at=now - timedelta(minutes=1)
    )


async def post_vote(
    api: ApiRig,
    session: dict[str, Any] | None,
    poll_id: uuid.UUID | str,
    option_id: uuid.UUID | str,
    key: uuid.UUID | None = None,
) -> httpx.Response:
    """B34b: `POST /v1/polls/{poll_id}/votes` as `session` (None: a guest) with `{optionId}`."""
    headers = (
        {"Idempotency-Key": str(key or uuid.uuid4())} if session is None else api.write_headers(session, key)
    )
    return await api.client.post(
        f"/v1/polls/{poll_id}/votes", json={"optionId": str(option_id)}, headers=headers
    )
