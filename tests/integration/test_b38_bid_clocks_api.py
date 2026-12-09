"""B38: each bid's clock in `GET /drops/{dropId}/bids` (contract 0.13.47), on a real drop.

The database clock is frozen (`tests/_fake_clock.py`, B13a): the engine starts the drop 2 s late, bids land
at chosen milliseconds, two admins pause and resume it, and the clock steps back once (B15's floor). Every
expected `resetS` / `clockLeftMs` is a literal worked out from that timeline, not read back from the rows.

Phases (from live time, reset): 0 s → 60 s, 100 s → 30 s, 200 s → 10 s (the last call).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import pytest

from app.core.hashchain import iso_ms
from app.modules.audit.interface import write as audit_write
from app.modules.bids.service import BidCommand, place_bid
from app.modules.lifecycle.interface import CommandContext, apply_command, start_drop, write_command_audit
from app.modules.lifecycle.interface import lock as lock_drop
from app.shared.db import db_now_ms, tx
from app.shared.idempotency import request_hash
from tests._bidders import live_drop, register
from tests._drops import insert_drop, insert_product
from tests._fake_clock import FakeClock, fake_clock
from tests._payments import PayRig
from tests.contract.test_b05_responses_match_contract import check

pytestmark = pytest.mark.slow  # a database test (B13d D3)

PHASES = ((0, 60), (100, 30), (200, 10))
MS = timedelta(milliseconds=1)
REASON, NOTE = "B38 short break", "B38 approver note"
BIDS = "/drops/{dropId}/bids"


@pytest.fixture
async def clock(pay: PayRig) -> AsyncIterator[FakeClock]:
    async with fake_clock(pay) as fake:
        yield fake


async def _bid(clock: FakeClock, at: datetime, user: uuid.UUID, drop: uuid.UUID, n: int) -> None:
    await clock.freeze(at)
    body = {"expectedBidNumber": n, "useFreeToken": False}
    cmd = BidCommand(
        user_id=user,
        drop_id=drop,
        key=str(uuid.uuid4()),
        expected_bid_number=n,
        use_free_token=False,
        request_hash=request_hash("POST", f"/drops/{drop}/bids", body),
    )
    response = await place_bid(clock.engine, cmd, may_retry=None, ceiling=None)
    assert response.status_code == 201, response.body


async def _command(
    clock: FakeClock, at: datetime, drop: uuid.UUID, command: str, ids: list[uuid.UUID] | None = None
) -> None:
    """An approved pause or resume as the second admin's approval applies it, its audit row last. `ids`
    collects the approval, requester and approver ids it wrote."""
    await clock.freeze(at)
    approval, requester, approver = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    if ids is not None:
        ids.extend((approval, requester, approver))
    ctx = CommandContext(approval, requester, approver, REASON, NOTE)
    async with tx(clock.engine) as conn:
        result = await apply_command(conn, command, await lock_drop(conn, drop), await db_now_ms(conn), ctx)
        await write_command_audit(conn, drop, ctx, result)


async def _players(pay: PayRig, drop: uuid.UUID, n: int) -> list[tuple[dict[str, Any], uuid.UUID]]:
    people = [await pay.user(i) for i in range(n)]
    async with tx(pay.engine) as conn:
        now = await db_now_ms(conn)
        for _, user in people:
            await register(conn, drop, user, 0, now)
    for _, user in people:
        await pay.fund(user, 50_000)
    return people


async def _log(
    pay: PayRig, contract: dict[str, Any], drop: uuid.UUID, session: dict[str, Any], **params: Any
) -> Any:
    resp = await pay.api.client.get(f"/v1/drops/{drop}/bids", params=params, headers=pay.api.bearer(session))
    assert resp.status_code == 200, resp.text
    check(contract, "GET", BIDS, resp, set())
    return resp


async def test_clocks_across_phases_pauses_and_the_floor(
    pay: PayRig, clock: FakeClock, contract: dict[str, Any]
) -> None:
    """Bid 1 against a late start; back to back; a bid that doesn't move the deadline (a step down to 30 s
    with 58 s left); a pause and resume (the 5 minutes paused use none of the clock); a bid on B15's floor
    after the clock steps back; a bid 1 ms before its deadline; the last call's 10 s."""
    async with tx(pay.engine) as conn:
        drop, start_at = await insert_drop(
            conn, await insert_product(conn), start_in=timedelta(0), entry_fee_santim=0, phases=PHASES
        )
    (sa, a), (_, b) = await _players(pay, drop, 2)
    s = start_at + timedelta(seconds=2)  # the engine starts 2 s late: the first deadline is s + 60 s
    await clock.freeze(s)
    async with tx(clock.engine) as conn:
        assert (await start_drop(conn, drop)).result == "DONE"

    sec = timedelta(seconds=1)
    await _bid(clock, s + 56_588 * MS, a, drop, 1)  # 3.412 s left of the first 60 s
    await _bid(clock, s + 56_588 * MS, b, drop, 1)  # back to back, same millisecond: the whole 60 s
    await _bid(clock, s + 99 * sec, a, drop, 2)  # 17.588 s left; deadline s + 159 s
    await _bid(clock, s + 101 * sec, b, drop, 2)  # 30 s phase, 58 s left: the deadline stays at s + 159 s
    admin_ids: list[uuid.UUID] = []
    await _command(clock, s + 111 * sec, drop, "pause", admin_ids)  # 48 s left
    await _command(clock, s + 411 * sec, drop, "resume", admin_ids)  # s + 411 + max(48, 30) = s + 459 s
    await _bid(clock, s + 412_234 * MS, a, drop, 3)  # 46.766 s left (the pause used none); stays s + 459 s
    await _bid(
        clock, s + 412_234 * MS - 300 * MS, b, drop, 3
    )  # the clock steps back: the floor's millisecond
    await _bid(
        clock, s + 458_999 * MS, a, drop, 4
    )  # 1 ms before the deadline; live 158.999 s → s + 488.999 s
    await _bid(clock, s + 488 * sec, b, drop, 4)  # 0.999 s left → s + 518 s
    await _bid(clock, s + 505 * sec, a, drop, 5)  # live 205 s: the last call, 13 s left, deadline stays
    await _bid(clock, s + 515_500 * MS, b, drop, 5)  # 2.5 s left: the last call's 10 s
    await clock.freeze(None)

    resp = await _log(pay, contract, drop, sa)
    items = resp.json()["items"]
    assert [(i["seq"], i["clockLeftMs"], i["resetS"]) for i in items] == [
        (1, 3_412, 60),
        (2, 60_000, 60),
        (3, 17_588, 60),
        (4, 58_000, 58),
        (5, 46_766, 47),
        (6, 46_766, 47),
        (7, 1, 30),
        (8, 999, 30),
        (9, 13_000, 13),
        (10, 2_500, 10),
    ]
    assert items[5]["acceptedAt"] == iso_ms(s + 412_234 * MS)  # bid 6 took the floor, not the stepped clock
    # the first row of any page has its previous bid: newest first from bid 7, then one at a time
    desc = (await _log(pay, contract, drop, sa, order="desc", beforeSeq=8, limit=1)).json()["items"]
    assert desc == [items[6]]
    one = (await _log(pay, contract, drop, sa, afterSeq=4, limit=1)).json()["items"]
    assert one == [items[4]]
    # the audit rows give two values only: nothing of the admins' reason, note or ids reaches the page
    assert REASON not in resp.text and NOTE not in resp.text
    assert len(admin_ids) == 6 and not any(str(i) in resp.text for i in admin_ids)


async def test_stand_in_start_gives_null_for_bid_one(
    pay: PayRig, clock: FakeClock, contract: dict[str, Any]
) -> None:
    """A drop made LIVE without the engine (tests, `make seed-drop`) has no record of its first deadline: bid
    1's `clockLeftMs` is null, never a guess; bid 2's is exact from bid 1's stored deadline."""
    drop = await live_drop(
        pay.engine, phases=PHASES, deadline_in=timedelta(seconds=40), started_ago=timedelta(0)
    )
    (sa, a), (_, b) = await _players(pay, drop, 2)
    started = (await pay.one("SELECT started_at FROM drops WHERE id = :d", d=drop)).started_at
    await _bid(clock, started + 5 * timedelta(seconds=1), a, drop, 1)  # deadline started + 65 s
    await _bid(clock, started + 20 * timedelta(seconds=1), b, drop, 1)
    await clock.freeze(None)
    items = (await _log(pay, contract, drop, sa)).json()["items"]
    assert [(i["seq"], i["clockLeftMs"], i["resetS"]) for i in items] == [(1, None, 60), (2, 45_000, 60)]


async def _engine_started(pay: PayRig, clock: FakeClock) -> tuple[uuid.UUID, datetime, list[Any]]:
    """A drop the engine started on time (at its `start_at`, frozen), with two funded players."""
    async with tx(pay.engine) as conn:
        drop, start_at = await insert_drop(
            conn, await insert_product(conn), start_in=timedelta(0), entry_fee_santim=0, phases=PHASES
        )
    players = await _players(pay, drop, 2)
    await clock.freeze(start_at)
    async with tx(clock.engine) as conn:
        assert (await start_drop(conn, drop)).result == "DONE"
    return drop, start_at, players


async def test_resumes_before_bid_one_and_two_in_one_gap(
    pay: PayRig, clock: FakeClock, contract: dict[str, Any]
) -> None:
    """Review MINOR 1, through the real `_resume` and its audit SQL: a pause before any bid (`lastSeq` 0)
    sets bid 1's deadline over the start's, and of two pauses between bid 2 and bid 3 the later resume's
    deadline is the one in force."""
    drop, s, ((sa, a), (_, b)) = await _engine_started(pay, clock)
    sec = timedelta(seconds=1)
    await _command(clock, s + 10 * sec, drop, "pause")  # 50 s left of the first 60 s
    await _command(clock, s + 70 * sec, drop, "resume")  # s + 70 + max(50, 60) = s + 130 s
    await _bid(clock, s + 100 * sec, a, drop, 1)  # 30 s left; live 40 s → s + 160 s
    await _bid(clock, s + 110 * sec, b, drop, 1)  # 50 s left → s + 170 s
    await _command(clock, s + 120 * sec, drop, "pause")  # 50 s left
    await _command(clock, s + 130 * sec, drop, "resume")  # s + 130 + max(50, 60) = s + 190 s
    await _command(clock, s + 140 * sec, drop, "pause")  # 50 s left
    await _command(clock, s + 200 * sec, drop, "resume")  # s + 200 + max(50, 60) = s + 260 s
    await _bid(clock, s + 205 * sec, a, drop, 2)  # 55 s left; live 75 s → s + 265 s
    await clock.freeze(None)
    items = (await _log(pay, contract, drop, sa)).json()["items"]
    assert [(i["seq"], i["clockLeftMs"], i["resetS"]) for i in items] == [
        (1, 30_000, 60),
        (2, 50_000, 60),
        (3, 55_000, 60),
    ]


@pytest.mark.parametrize(
    ("actor", "last_seq"),
    [("ADMIN", None), ("ENGINE", "1")],
    ids=["before-B21f-no-lastSeq", "not-the-admin-command"],
)
async def test_an_unreadable_resume_row_nulls_every_clock(
    pay: PayRig, clock: FakeClock, contract: dict[str, Any], actor: str, last_seq: str | None
) -> None:
    """A resume row from before B21f (no `lastSeq`) or not written by the admin command: no bid's place
    against it is known, so every `clockLeftMs` of the drop is null (`resetS` stays: the bid's own row)."""
    drop, s, ((sa, a), (_, b)) = await _engine_started(pay, clock)
    sec = timedelta(seconds=1)
    await _bid(clock, s + 10 * sec, a, drop, 1)
    await _bid(clock, s + 20 * sec, b, drop, 1)
    await clock.freeze(None)
    data: dict[str, Any] = {"deadlineAt": iso_ms(s + 500 * sec), "pausedMs": 1000, "pausedTotalMs": 1000}
    if last_seq is not None:
        data["lastSeq"] = int(last_seq)
    async with tx(pay.engine) as conn:  # hand-written: the audit chain stays whole (its own writer)
        await audit_write(
            conn,
            actor_type=actor,
            actor_id=None,
            action="drop.resumed",
            entity="drop",
            entity_id=drop,
            data=data,
        )
    items = (await _log(pay, contract, drop, sa)).json()["items"]
    assert [(i["seq"], i["clockLeftMs"], i["resetS"]) for i in items] == [(1, None, 60), (2, None, 60)]
