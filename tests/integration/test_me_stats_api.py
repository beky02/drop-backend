"""B22e (plan criteria 2b–2e): `Me.stats` and `Me.onboarding` in `GET /me`, each answer checked against the
contract (0.13.29).

- Accounts come the real ways (sign-up, the telebirr mock's login, `make_bidders`' telebirr-made rows).
- Joins are made as the join makes them (`tests/_bidders.register`); a refund comes from an admin's cancel, as
  the approval route applies it; a leave goes through `DELETE …/registrations`.
- Awards come from `tests/_claims.py::awarded_drop` (listed in `tests/meta/timed_in_verify.py`). A win "last
  month" is the award's `closed_at` moved by the superuser with the triggers off (the 0011 guard never lets it
  change).
- No test waits on a clock of its own (B13a). The month's start is computed from a database clock read, and
  the answer is accepted only when reads before and after it fall in the same Addis month (an order, not a
  bound).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.core.reports import addis_month_bounds_at
from app.modules.claims.interface import forfeit_expired
from app.modules.lifecycle.interface import CommandContext, apply_command, lock, write_command_audit
from app.shared.db import db_now_ms, tx
from app.shared.ids import uuid7
from tests._api import ApiRig
from tests._bidders import Bidder, make_bidders, register
from tests._claims import Awarded, awarded_drop, claims_rig, deadline_passed, superuser_sql
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests._signup import signup, signup_body, signup_token
from tests.contract.test_b04_responses_match_contract import check

pytestmark = pytest.mark.slow

NONE = {"dropsJoined": 0, "wins": 0, "monthWins": 0}
ONE_MS = timedelta(milliseconds=1)


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


# ---------------------------------------------------------------- helpers
def _bearer(who: Bidder | dict[str, Any]) -> dict[str, str]:
    token = who.token if isinstance(who, Bidder) else who["accessToken"]
    return {"Authorization": f"Bearer {token}"}


async def _me(rig: ApiRig, who: Bidder | dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    resp: httpx.Response = await rig.client.get("/v1/me", headers=_bearer(who))
    check(contract, "GET", "/me", resp)
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def _people(rig: ApiRig, n: int) -> list[Bidder]:
    return await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, n, prefix="Stats")


async def _scheduled(rig: ApiRig, *who: Bidder) -> uuid.UUID:
    """A SCHEDULED drop 3 hours away (free entry), `who` registered as the join registers them."""
    async with tx(rig.engine) as conn:
        product = await insert_product(conn)
        drop, _ = await insert_drop(conn, product, start_in=timedelta(hours=3), entry_fee_santim=0)
        now = await db_now_ms(conn)
        for bidder in who:
            await register(conn, drop, bidder.user_id, 0, now)
    return drop


async def _cancel(rig: ApiRig, drop: uuid.UUID) -> None:
    """An approved admin cancel, as the approval route applies it: every registration REFUNDED."""
    async with tx(rig.engine) as conn:
        locked = await lock(conn, drop)
        ctx = CommandContext(uuid7(), uuid7(), uuid7(), "supplier failed", "test")
        result = await apply_command(conn, "cancel", locked, await db_now_ms(conn), ctx)
        await write_command_audit(conn, drop, ctx, result)


async def _won_by(clean_db: DbUrls, won: Awarded, winner: Bidder) -> None:
    """The award of `won` belongs to `winner`, who joined that drop too (test data: one account's second win,
    without another rig)."""
    params = {"w": winner.user_id, "d": won.drop_id}
    await superuser_sql(clean_db.admin, "UPDATE awards SET winner_user_id = :w WHERE drop_id = :d", params)
    await superuser_sql(
        clean_db.admin,
        "INSERT INTO registrations (drop_id, user_id, registered_at) "
        "VALUES (:d, :w, date_trunc('milliseconds', clock_timestamp()))",
        params,
    )


# ---------------------------------------------------------------- a new account (criterion 2b)
async def test_a_new_account_has_no_stats(rig: ApiRig, contract: dict[str, Any]) -> None:
    made = await signup(rig, signup_body(await signup_token(rig)))
    assert made.status_code == 201, made.text
    for session in (made.json(), await rig.login()):  # by phone; by the telebirr login
        me = await _me(rig, session, contract)
        assert me["stats"] == NONE
        assert me["onboarding"] == {"dropJoined": False, "checklistHidden": False}


# ---------------------------------------------------------------- joins (criterion 2c)
async def test_joins_count_a_refunded_one_and_not_a_left_one(rig: ApiRig, contract: dict[str, Any]) -> None:
    """Plan P6: each registration counts, a REFUNDED one too (the drop was cancelled); leaving before the
    start deletes it, so it never counted."""
    (me,) = await _people(rig, 1)
    kept = await _scheduled(rig, me)
    assert (await _me(rig, me, contract))["onboarding"]["dropJoined"] is True
    cancelled = await _scheduled(rig, me)
    await _cancel(rig, cancelled)
    left = await _scheduled(rig, me)
    resp = await rig.client.delete(f"/v1/drops/{left}/registrations", headers=me.headers())
    assert resp.status_code == 204, resp.text
    body = await _me(rig, me, contract)
    assert body["stats"] == {"dropsJoined": 2, "wins": 0, "monthWins": 0}, (kept, cancelled)
    assert body["onboarding"] == {"dropJoined": True, "checklistHidden": False}


async def test_only_a_left_join_is_no_join(rig: ApiRig, contract: dict[str, Any]) -> None:
    (me,) = await _people(rig, 1)
    drop = await _scheduled(rig, me)
    resp = await rig.client.delete(f"/v1/drops/{drop}/registrations", headers=me.headers())
    assert resp.status_code == 204, resp.text
    body = await _me(rig, me, contract)
    assert (body["stats"], body["onboarding"]["dropJoined"]) == (NONE, False)


# ---------------------------------------------------------------- wins (criterion 2d)
async def test_wins_and_month_wins_across_the_addis_month_start(
    rig: ApiRig, clean_db: DbUrls, contract: dict[str, Any]
) -> None:
    """Plan P7: `wins` counts every award, a forfeited one included; `monthWins` those closed in this Addis
    month, from the DB clock. One win closed 1 ms before the month's start, one exactly at it."""
    last_month = await awarded_drop(rig, losers=1, prefix="Last")
    this_month = await awarded_drop(rig, losers=0, prefix="This")
    await _won_by(clean_db, this_month, last_month.winner)
    winner = last_month.winner
    await deadline_passed(clean_db.admin, last_month.drop_id)
    assert await forfeit_expired(rig.engine) == 1  # the older prize forfeited: still a win

    for _ in range(3):  # a real Addis month start between the reads: set the times again and read again
        before = await rig.db_now()
        start, _end = addis_month_bounds_at(before)
        for won, at in ((last_month, start - ONE_MS), (this_month, start)):
            await superuser_sql(
                clean_db.admin,
                "UPDATE awards SET closed_at = :at WHERE drop_id = :d",
                {"at": at, "d": won.drop_id},
            )
        me = await _me(rig, winner, contract)
        if addis_month_bounds_at(await rig.db_now())[0] == start:
            break
    else:  # pragma: no cover - three month starts in a row
        raise AssertionError("the Addis month kept changing")
    assert me["stats"] == {"dropsJoined": 2, "wins": 2, "monthWins": 1}
    assert me["onboarding"]["dropJoined"] is True

    await superuser_sql(  # both before the month: no win this month, both still wins
        clean_db.admin,
        "UPDATE awards SET closed_at = :at WHERE drop_id = :d",
        {"at": start - ONE_MS, "d": this_month.drop_id},
    )
    if addis_month_bounds_at(await rig.db_now())[0] == start:
        assert (await _me(rig, winner, contract))["stats"] == {"dropsJoined": 2, "wins": 2, "monthWins": 0}


# ---------------------------------------------------------------- privacy (criterion 2e)
async def test_stats_are_the_callers_own(rig: ApiRig, contract: dict[str, Any]) -> None:
    """Another player's joins and wins never reach your counts: the loser of a drop has joined it and won
    nothing; a stranger has nothing at all."""
    won = await awarded_drop(rig, losers=1)
    stranger, joiner = await _people(rig, 2)
    await _scheduled(rig, joiner, won.winner)
    winner = (await _me(rig, won.winner, contract))["stats"]
    assert (winner["dropsJoined"], winner["wins"]) == (2, 1)  # its month: the test above
    assert (await _me(rig, won.losers[0], contract))["stats"] == {"dropsJoined": 1, "wins": 0, "monthWins": 0}
    assert (await _me(rig, joiner, contract))["stats"] == {"dropsJoined": 1, "wins": 0, "monthWins": 0}
    stranger_me = await _me(rig, stranger, contract)
    assert (stranger_me["stats"], stranger_me["onboarding"]["dropJoined"]) == (NONE, False)
