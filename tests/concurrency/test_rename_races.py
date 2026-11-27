"""B16e criterion 3: the rename against a drop going LIVE, a join, and another rename, forced where the order
matters (B16c's and B16d's style: a holder connection, the request seen waiting in `pg_locks`, then the holder
lets go).

- **A go-LIVE first:** it holds the user's SCHEDULED drop `FOR UPDATE` (as the engine's `lock_for_lifecycle`);
  the rename's `FOR SHARE` waits, then re-reads the status: LIVE → 409 `HANDLE_LOCKED_LIVE`, nothing changed.
- **The rename first:** held at its last lock (the audit lock, after its UPDATE), it holds the drop
  `FOR SHARE`; a go-LIVE waits for it, then goes LIVE and reads the new handle
  (`users.interface.public_identities`, what the live room shows: registrations hold no handle).
- **A join between the read and the locks:** the rename waits on one of the user's drops while the user joins
  another; after its user lock it reads the registrations again → 503, nothing changed; the retry renames.
- **Two renames to one handle** (any case): the second's UPDATE waits on the first's index entry → 409
  `HANDLE_TAKEN`. **Two renames of one user:** the second waits on the user's row → 409
  `HANDLE_CHANGE_TOO_SOON`.

No clock read or deadline here (B13a): the waits are counted in `pg_locks` by iterations, bounded on the
server by the 2 s `lock_timeout`.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.modules.audit.interface import AUDIT_LOCK_KEY
from app.modules.users.interface import public_identities
from app.shared.db import db_now_ms, tx
from tests._api import ApiRig
from tests._bidders import Bidder, make_bidders, register
from tests._drops import insert_drop, insert_product, move_status
from tests._signup import account_with_handle

pytestmark = pytest.mark.slow


async def _waiters(engine: AsyncEngine) -> int:
    async with engine.connect() as probe:
        return int(
            (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE NOT granted "
                        "AND locktype IN ('tuple', 'transactionid', 'relation', 'advisory') "
                        "AND (database IS NULL "
                        "OR database = (SELECT oid FROM pg_database WHERE datname = current_database()))"
                    )
                )
            ).scalar_one()
        )


async def _until_waiting(engine: AsyncEngine, n: int = 1) -> None:
    for _ in range(100):  # each wait is bounded on the server side (2 s lock_timeout)
        if await _waiters(engine) >= n:
            return
        await asyncio.sleep(0.01)
    pytest.fail(f"never saw {n} request(s) waiting on the holder's locks")


async def _bidders(api: ApiRig, n: int = 1) -> list[Bidder]:
    return await make_bidders(api.engine, api.jwt_keys, api.settings, None, n, prefix="Racer")


async def _rename(api: ApiRig, bidder: Bidder, handle: str) -> httpx.Response:
    return await api.client.patch("/v1/me/handle", json={"handle": handle}, headers=bidder.headers())


async def _scheduled_drop(engine: AsyncEngine, user_id: uuid.UUID | None = None) -> uuid.UUID:
    """A free SCHEDULED drop, open for joining (opens a day before a start 2 h away); joined if `user_id`."""
    async with tx(engine) as conn:
        product = await insert_product(conn)
        drop, _ = await insert_drop(conn, product, entry_fee_santim=0)
        if user_id is not None:
            await register(conn, drop, user_id, 0, await db_now_ms(conn))
    return drop


async def _user(engine: AsyncEngine, user_id: uuid.UUID) -> Any:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text("SELECT handle, handle_changed_at FROM users WHERE id = :u"), {"u": user_id}
            )
        ).one()


async def _hold_audit(holder: AsyncConnection) -> None:
    """As another audited write still running: every audit write waits for it (the global lock)."""
    await holder.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": AUDIT_LOCK_KEY})


def _code(resp: httpx.Response) -> str:
    code: str = resp.json()["code"]
    return code


async def test_go_live_first_then_rename_is_locked_live(api: ApiRig) -> None:
    (bidder,) = await _bidders(api)
    drop = await _scheduled_drop(api.engine, bidder.user_id)
    async with api.engine.connect() as holder:  # the engine's start: the drop FOR UPDATE, LIVE, not committed
        await move_status(holder, drop, "LIVE")
        rename = asyncio.create_task(_rename(api, bidder, "Kebede_8"))
        await _until_waiting(api.engine, 1)  # read SCHEDULED unlocked; its FOR SHARE waits
        await holder.commit()
        resp = await rename
    assert (resp.status_code, _code(resp)) == (409, "HANDLE_LOCKED_LIVE"), resp.text
    assert await _user(api.engine, bidder.user_id) == (bidder.handle, None)


async def test_rename_first_go_live_waits_and_sees_the_new_handle(api: ApiRig) -> None:
    (bidder,) = await _bidders(api)
    drop = await _scheduled_drop(api.engine, bidder.user_id)
    async with api.engine.connect() as holder:
        await _hold_audit(holder)
        rename = asyncio.create_task(_rename(api, bidder, "Kebede_8"))
        await _until_waiting(api.engine, 1)  # renamed, the drop held FOR SHARE, waiting on the audit lock

        async def go_live() -> str:
            async with tx(api.engine) as conn:
                await move_status(conn, drop, "LIVE")  # its first statement: the drop FOR UPDATE
                return (await public_identities(conn, [bidder.user_id]))[bidder.user_id].handle

        start = asyncio.create_task(go_live())
        await _until_waiting(api.engine, 2)  # the go-LIVE waits for the rename's FOR SHARE
        assert not start.done()
        await holder.rollback()
        resp, seen = await rename, await start
    assert resp.status_code == 200, resp.text
    assert seen == "Kebede_8"  # the drop went LIVE after the rename committed, with the new handle
    async with api.engine.connect() as conn:
        status = (
            await conn.execute(text("SELECT status FROM drops WHERE id = :d"), {"d": drop})
        ).scalar_one()
    assert status == "LIVE"


async def test_join_committed_between_read_and_locks_is_503(api: ApiRig) -> None:
    (bidder,) = await _bidders(api)
    held = await _scheduled_drop(api.engine, bidder.user_id)
    other = await _scheduled_drop(api.engine)
    async with api.engine.connect() as holder:  # the user's drop busy (an admin command, say)
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": held})
        rename = asyncio.create_task(_rename(api, bidder, "Kebede_8"))
        await _until_waiting(api.engine, 1)  # read its registrations (one: `held`), waits on `held`
        joined = await api.client.post(f"/v1/drops/{other}/registrations", headers=bidder.headers())
        assert joined.status_code == 201, joined.text  # the user's row isn't locked yet: the join commits
        await holder.rollback()
        resp = await rename
    assert resp.status_code == 503 and resp.headers.get("retry-after") == "1", resp.text
    assert _code(resp) == "INTERNAL"
    assert await _user(api.engine, bidder.user_id) == (bidder.handle, None)  # nothing changed
    async with api.engine.connect() as conn:
        audited = (
            await conn.execute(text("SELECT count(*) FROM audit_log WHERE action = 'user.handle_changed'"))
        ).scalar_one()
    assert audited == 0
    retried = await _rename(api, bidder, "Kebede_8")  # both drops locked this time
    assert retried.status_code == 200, retried.text


async def test_a_join_in_flight_at_the_user_lock_is_503(api: ApiRig) -> None:
    """Concurrency review MINOR 4a: a join's INSERT not committed yet holds KEY SHARE on the user's row; the
    rename's `FOR UPDATE` waits for it, then the re-read sees the registration → 503, nothing changed."""
    (bidder,) = await _bidders(api)
    other = await _scheduled_drop(api.engine)
    async with api.engine.connect() as holder:  # as a join between its INSERT and its commit
        await holder.execute(
            text(
                "INSERT INTO registrations (drop_id, user_id, registered_at) "
                "VALUES (:d, :u, date_trunc('milliseconds', clock_timestamp()))"
            ),
            {"d": other, "u": bidder.user_id},
        )
        rename = asyncio.create_task(_rename(api, bidder, "Kebede_8"))
        await _until_waiting(api.engine, 1)  # the rename's FOR UPDATE waits on the join's KEY SHARE
        await holder.commit()
        resp = await rename
    assert resp.status_code == 503 and resp.headers.get("retry-after") == "1", resp.text
    assert await _user(api.engine, bidder.user_id) == (bidder.handle, None)


async def test_a_join_after_the_user_lock_waits_and_both_succeed(api: ApiRig) -> None:
    """Concurrency review MINOR 4b: a join that comes after the rename's user lock waits on the row (its
    INSERT's KEY SHARE) and commits after the rename: no deadlock, both succeed."""
    (bidder,) = await _bidders(api)
    other = await _scheduled_drop(api.engine)
    async with api.engine.connect() as holder:
        await _hold_audit(holder)
        rename = asyncio.create_task(_rename(api, bidder, "Kebede_8"))
        await _until_waiting(api.engine, 1)  # renamed, holding the user's row, waiting on the audit lock
        join = asyncio.create_task(
            api.client.post(f"/v1/drops/{other}/registrations", headers=bidder.headers())
        )
        await _until_waiting(api.engine, 2)  # the join's INSERT waits on the user's row
        await holder.rollback()
        renamed, joined = await rename, await join
    assert renamed.status_code == 200, renamed.text
    assert joined.status_code == 201, joined.text


async def test_two_renames_to_one_handle_any_case(api: ApiRig) -> None:
    first, second = await _bidders(api, 2)
    async with api.engine.connect() as holder:
        await _hold_audit(holder)
        one = asyncio.create_task(_rename(api, first, "Abebe_7"))
        await _until_waiting(api.engine, 1)  # renamed (not committed), waiting on the audit lock
        two = asyncio.create_task(_rename(api, second, "ABEBE_7"))
        await _until_waiting(api.engine, 2)  # its UPDATE waits on the first's index entry
        await holder.rollback()
        won, lost = await one, await two
    assert won.status_code == 200, won.text
    assert (lost.status_code, _code(lost)) == (409, "HANDLE_TAKEN"), lost.text
    assert (await _user(api.engine, second.user_id)).handle == second.handle


async def test_two_renames_of_one_user(api: ApiRig) -> None:
    (bidder,) = await _bidders(api)
    async with api.engine.connect() as holder:
        await _hold_audit(holder)
        one = asyncio.create_task(_rename(api, bidder, "Kebede_8"))
        await _until_waiting(api.engine, 1)  # renamed, holding the user's row, waiting on the audit lock
        two = asyncio.create_task(_rename(api, bidder, "Kebede_9"))
        await _until_waiting(api.engine, 2)  # another key: waits on the user's row
        await holder.rollback()
        won, lost = await one, await two
    assert won.status_code == 200, won.text
    assert (lost.status_code, _code(lost)) == (409, "HANDLE_CHANGE_TOO_SOON"), lost.text
    assert "nextChangeAt" in lost.json()
    assert (await _user(api.engine, bidder.user_id)).handle == "Kebede_8"


REFUSALS: dict[str, tuple[str, str]] = {
    "too_soon": ("Kebede_9", "HANDLE_CHANGE_TOO_SOON"),
    "taken": ("abebe_7", "HANDLE_TAKEN"),
    "own": ("Kebede_8", "HANDLE_TAKEN"),
}


@pytest.mark.parametrize("why", sorted(REFUSALS))
async def test_a_rename_sure_to_fail_takes_no_drop_lock(api: ApiRig, why: str) -> None:
    """Security review M1: your own handle, the 30 days and another account's handle refuse before any drop
    lock, so a loop of refused renames never queues on (or starves a go-LIVE of) the user's drops."""
    (bidder,) = await _bidders(api)
    await account_with_handle(api.engine, "Abebe_7")
    if why != "taken":  # renamed to Kebede_8 just now: its own handle, and the 30 days running
        assert (await _rename(api, bidder, "Kebede_8")).status_code == 200
    drop = await _scheduled_drop(api.engine, bidder.user_id)
    handle, code = REFUSALS[why]
    async with api.engine.connect() as holder:  # the drop busy (the engine starting it, say)
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": drop})
        resp = await _rename(api, bidder, handle)  # answered while the holder still holds the drop: a
        await holder.rollback()  # regression would wait on it for the 2 s lock_timeout, then answer 503
    assert (resp.status_code, _code(resp)) == (409, code), resp.text
