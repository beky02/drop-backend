"""B16e criterion 2: the rename, `PATCH /me/handle` (contract 0.13.8), on the Testcontainers DB.

O13's rule (422 + `reason`), taken in any case or exactly your own (409 `HANDLE_TAKEN`), once per 30 days on
the database clock (409 `HANDLE_CHANGE_TOO_SOON` + `nextChangeAt`; the window is moved into the past on the
row, never slept: B13a), never while registered in a LIVE or PAUSED drop (409 `HANDLE_LOCKED_LIVE`), the key
replay, the consent gate, the audit row, and past bids and the public log unchanged.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.handles import HANDLE_CHANGE_INTERVAL_MS
from app.core.hashchain import iso_ms
from app.shared.db import db_now_ms, tx
from tests._api import ApiRig
from tests._bidders import Bidder, live_drop, make_bidders, post_bid, register
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product, legacy_gate_postpone, move_status
from tests._keys import KeySet
from tests._public_log import log_rig
from tests._signup import account_with_handle, signup, signup_body, signup_token

pytestmark = pytest.mark.slow

INTERVAL = timedelta(milliseconds=HANDLE_CHANGE_INTERVAL_MS)


async def _rename(
    rig: ApiRig, who: Bidder | dict[str, Any], handle: str, key: uuid.UUID | None = None
) -> httpx.Response:
    headers = who.headers(key) if isinstance(who, Bidder) else rig.write_headers(who, key)
    return await rig.client.patch("/v1/me/handle", json={"handle": handle}, headers=headers)


async def _bidder(rig: ApiRig, drop: uuid.UUID | None = None) -> Bidder:
    """A consented user whose handle follows O13 (letters only: `make_bidders`' hex suffix can hold more than
    five digits, which the rule refuses before anything else)."""
    (bidder,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1, prefix="Renamer")
    bidder.handle = "Ren_" + "".join(chr(ord("a") + int(c, 16)) for c in bidder.user_id.hex[-8:])
    async with rig.engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET handle = :h WHERE id = :u"), {"h": bidder.handle, "u": bidder.user_id}
        )
    return bidder


async def _user(engine: AsyncEngine, user_id: uuid.UUID) -> Any:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text("SELECT handle, handle_changed_at FROM users WHERE id = :u"), {"u": user_id}
            )
        ).one()


async def _age_rename(engine: AsyncEngine, user_id: uuid.UUID, by: timedelta) -> None:
    """Move the user's last rename `by` into the past (the 30 days pass without sleeping)."""
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE users SET handle_changed_at = handle_changed_at - make_interval(secs => :s) "
                "WHERE id = :u"
            ),
            {"s": by.total_seconds(), "u": user_id},
        )


async def _drop_in(
    engine: AsyncEngine, user_id: uuid.UUID, status: str, start_in: timedelta = timedelta(hours=2)
) -> uuid.UUID:
    """A free drop the user joined while it was SCHEDULED, then walked to `status` (POSTPONED: an old gate
    postpone, B25d: no transition makes one since 0024)."""
    async with tx(engine) as conn:
        product = await insert_product(conn)
        drop, _ = await insert_drop(conn, product, entry_fee_santim=0, start_in=start_in)
        await register(conn, drop, user_id, 0, await db_now_ms(conn))
        if status != "POSTPONED":
            await move_status(conn, drop, status)
    if status == "POSTPONED":
        await legacy_gate_postpone(engine, drop, events=False)
    return drop


def _code(resp: httpx.Response) -> str:
    code: str = resp.json()["code"]
    return code


# ---------------------------------------------------------------- the rule and taken
@pytest.mark.parametrize(
    ("handle", "reason"),
    [
        ("ab", "TOO_SHORT"),
        ("A" * 17, "TOO_LONG"),
        ("_abc", "BAD_CHARACTERS"),
        ("ab cd", "BAD_CHARACTERS"),
        ("Selamሰላም", "MIXED_SCRIPTS"),
        ("Selam1234567", "NOT_ALLOWED"),
    ],
)
async def test_each_reason_is_422(api: ApiRig, handle: str, reason: str) -> None:
    bidder = await _bidder(api)
    resp = await _rename(api, bidder, handle)
    assert resp.status_code == 422, resp.text
    assert (_code(resp), resp.json()["reason"]) == ("HANDLE_INVALID", reason)
    assert (await _user(api.engine, bidder.user_id)).handle == bidder.handle


@pytest.mark.parametrize("spelling", ["Abebe_7", "abebe_7", "ABEBE_7"])
async def test_taken_in_any_case_is_409(api: ApiRig, spelling: str) -> None:
    await account_with_handle(api.engine, "Abebe_7")
    bidder = await _bidder(api)
    resp = await _rename(api, bidder, spelling)
    assert (resp.status_code, _code(resp)) == (409, "HANDLE_TAKEN"), resp.text
    assert await _user(api.engine, bidder.user_id) == (bidder.handle, None)


async def test_your_exact_handle_is_409(api: ApiRig) -> None:
    bidder = await _bidder(api)
    resp = await _rename(api, bidder, bidder.handle)
    assert (resp.status_code, _code(resp)) == (409, "HANDLE_TAKEN"), resp.text
    assert (await _user(api.engine, bidder.user_id)).handle_changed_at is None


async def test_a_case_only_change_counts_as_the_rename(api: ApiRig) -> None:
    """D2 (the owner, 27 Nov 2026): `renamer_…` → `RENAMER_…` is a rename, and the 30 days start."""
    bidder = await _bidder(api)
    first = await _rename(api, bidder, bidder.handle.upper())
    assert first.status_code == 200, first.text
    assert first.json()["handle"] == bidder.handle.upper()
    second = await _rename(api, bidder, "Kebede_8")
    assert (second.status_code, _code(second)) == (409, "HANDLE_CHANGE_TOO_SOON"), second.text


# ---------------------------------------------------------------- once per 30 days
async def test_first_rename_right_after_signup(api: ApiRig) -> None:
    made = await signup(api, signup_body(await signup_token(api), "Selam_42"))
    assert made.status_code == 201, made.text
    session = made.json()
    resp = await _rename(api, session, "Tigist_5")
    assert resp.status_code == 200, resp.text
    assert (await api.me(session))["handle"] == "Tigist_5"


async def test_second_rename_within_30_days_then_after(api: ApiRig) -> None:
    bidder = await _bidder(api)
    first = await _rename(api, bidder, "Kebede_8")
    assert first.status_code == 200, first.text
    row = await _user(api.engine, bidder.user_id)
    changed_at: datetime = row.handle_changed_at
    assert first.json() == {"handle": "Kebede_8", "handleChangeableAt": iso_ms(changed_at + INTERVAL)}

    await _age_rename(api.engine, bidder.user_id, INTERVAL - timedelta(minutes=1))  # 1 min short
    soon = await _rename(api, bidder, "Kebede_9")
    assert (soon.status_code, _code(soon)) == (409, "HANDLE_CHANGE_TOO_SOON"), soon.text
    aged = (await _user(api.engine, bidder.user_id)).handle_changed_at
    assert soon.json()["nextChangeAt"] == iso_ms(aged + INTERVAL)
    assert (await _user(api.engine, bidder.user_id)).handle == "Kebede_8"

    await _age_rename(api.engine, bidder.user_id, timedelta(minutes=2))  # now 30 days and 1 min ago
    later = await _rename(api, bidder, "Kebede_9")
    assert later.status_code == 200, later.text
    after = await _user(api.engine, bidder.user_id)
    assert after.handle == "Kebede_9" and after.handle_changed_at > changed_at  # the 30 days start again


# ---------------------------------------------------------------- never while live
@pytest.mark.parametrize("status", ["LIVE", "PAUSED"])
async def test_live_and_paused_lock_it(api: ApiRig, status: str) -> None:
    bidder = await _bidder(api)
    await _drop_in(api.engine, bidder.user_id, "SCHEDULED")  # another drop joined: no lock from it
    await _drop_in(api.engine, bidder.user_id, status)
    resp = await _rename(api, bidder, "Kebede_8")
    assert (resp.status_code, _code(resp)) == (409, "HANDLE_LOCKED_LIVE"), resp.text
    assert await _user(api.engine, bidder.user_id) == (bidder.handle, None)


@pytest.mark.parametrize(
    "status", ["SCHEDULED", "POSTPONED", "CLOSED", "AWARDED", "NO_WINNER", "FULFILLED", "CANCELLED"]
)
async def test_scheduled_postponed_and_ended_do_not(api: ApiRig, status: str) -> None:
    bidder = await _bidder(api)
    await _drop_in(api.engine, bidder.user_id, status)
    resp = await _rename(api, bidder, "Kebede_8")
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize(
    ("start_in", "status"),
    [
        (timedelta(seconds=-5), 409),  # due, not started yet
        (timedelta(seconds=30), 409),  # within a minute
        (timedelta(minutes=2), 200),
    ],
)
async def test_a_drop_you_joined_starting_within_a_minute_locks_it(
    api: ApiRig, start_in: timedelta, status: int
) -> None:
    """Concurrency review MINOR 1: a bid at the start reads its identity before its drop lock, so no rename
    commits in the minute before a joined drop's start."""
    bidder = await _bidder(api)
    await _drop_in(api.engine, bidder.user_id, "SCHEDULED", start_in=start_in)
    resp = await _rename(api, bidder, "Kebede_8")
    assert resp.status_code == status, resp.text
    if status == 409:
        assert _code(resp) == "HANDLE_LOCKED_LIVE"
        assert await _user(api.engine, bidder.user_id) == (bidder.handle, None)


async def test_a_live_drop_you_did_not_join_does_not_lock_it(api: ApiRig) -> None:
    await live_drop(api.engine)
    bidder = await _bidder(api)
    assert (await _rename(api, bidder, "Kebede_8")).status_code == 200


async def test_the_error_order(api: ApiRig) -> None:
    """The contract's order when several apply: the rule, LOCKED_LIVE, your own handle, TOO_SOON, another
    account's (contract-keeper MINOR 3)."""
    await account_with_handle(api.engine, "Abebe_7")
    live = await _bidder(api)
    await _drop_in(api.engine, live.user_id, "LIVE")
    invalid = await _rename(api, live, "ab")
    assert (invalid.status_code, _code(invalid)) == (422, "HANDLE_INVALID")  # the rule before LOCKED_LIVE
    own_live = await _rename(api, live, live.handle)
    assert (own_live.status_code, _code(own_live)) == (409, "HANDLE_LOCKED_LIVE")  # before your own handle

    recent = await _bidder(api)
    assert (await _rename(api, recent, "Kebede_8")).status_code == 200
    own_soon = await _rename(api, recent, "Kebede_8")
    assert (own_soon.status_code, _code(own_soon)) == (409, "HANDLE_TAKEN")  # your own before TOO_SOON
    taken_soon = await _rename(api, recent, "abebe_7")
    assert (taken_soon.status_code, _code(taken_soon)) == (409, "HANDLE_CHANGE_TOO_SOON")  # before another's


# ---------------------------------------------------------------- the key, the gate, the audit row
async def test_key_replay_and_another_body(api: ApiRig) -> None:
    bidder = await _bidder(api)
    key = uuid.uuid4()
    first = await _rename(api, bidder, "Kebede_8", key)
    assert first.status_code == 200, first.text
    replayed = await _rename(api, bidder, "Kebede_8", key)
    assert (replayed.status_code, replayed.json()) == (200, first.json())
    other = await _rename(api, bidder, "Kebede_9", key)
    assert (other.status_code, _code(other)) == (422, "VALIDATION"), other.text
    assert (await _user(api.engine, bidder.user_id)).handle == "Kebede_8"
    async with api.engine.connect() as conn:
        audited = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM audit_log WHERE action = 'user.handle_changed' AND entity_id = :u"
                ),
                {"u": bidder.user_id},
            )
        ).scalar_one()
    assert audited == 1  # the replay renamed nothing


async def test_an_error_is_not_stored_under_the_key(api: ApiRig) -> None:
    await account_with_handle(api.engine, "Abebe_7")
    bidder = await _bidder(api)
    key = uuid.uuid4()
    assert (await _rename(api, bidder, "Abebe_7", key)).status_code == 409
    retried = await _rename(api, bidder, "Abebe_8", key)  # the 409 left nothing under the key: a new request
    assert retried.status_code == 200, retried.text
    again = await _rename(api, bidder, "Abebe_7", key)  # now the key holds the 200: another body is refused
    assert (again.status_code, _code(again)) == (422, "VALIDATION"), again.text


async def test_consent_gate_403(api: ApiRig) -> None:
    session = await api.login()  # signed in, rules not accepted yet
    resp = await _rename(api, session, "Kebede_8")
    assert (resp.status_code, _code(resp)) == (403, "CONSENT_REQUIRED"), resp.text


async def test_no_key_is_422(api: ApiRig) -> None:
    bidder = await _bidder(api)
    headers = {"Authorization": bidder.headers()["Authorization"]}
    resp = await api.client.patch("/v1/me/handle", json={"handle": "Kebede_8"}, headers=headers)
    assert (resp.status_code, _code(resp)) == (422, "VALIDATION"), resp.text


@pytest.mark.parametrize("body", [{}, {"handle": ""}, {"handle": "Kebede_8", "x": 1}, {"handle": 7}])
async def test_a_body_that_isnt_exact_is_422(api: ApiRig, body: dict[str, Any]) -> None:
    bidder = await _bidder(api)
    resp = await api.client.patch("/v1/me/handle", json=body, headers=bidder.headers())
    assert (resp.status_code, _code(resp)) == (422, "VALIDATION"), resp.text


async def test_audit_row(api: ApiRig) -> None:
    bidder = await _bidder(api)
    assert (await _rename(api, bidder, "Kebede_8")).status_code == 200
    async with api.engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT actor_type, actor_id, entity, data FROM audit_log "
                    "WHERE action = 'user.handle_changed' AND entity_id = :u"
                ),
                {"u": bidder.user_id},
            )
        ).one()
    assert (row.actor_type, row.actor_id, row.entity) == ("USER", bidder.user_id, "user")
    assert row.data == {"handle": "Kebede_8", "previous": bidder.handle}


# ---------------------------------------------------------------- past bids keep their handle
@pytest.fixture
async def paid_rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as rig:
        yield rig


async def test_past_bids_and_the_public_log_keep_their_handle(paid_rig: ApiRig) -> None:
    rig = paid_rig
    drop = await live_drop(rig.engine)
    a, b = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 2)
    for bidder, n in ((a, 1), (b, 1), (a, 2)):
        resp = await post_bid(rig.client, bidder, drop, n)
        assert resp.status_code == 201, resp.text
    assert (await _rename(rig, a, "Kebede_8")).status_code == 409  # LIVE: locked
    async with tx(rig.engine) as conn:
        await move_status(conn, drop, "AWARDED")

    async def _read() -> tuple[Any, str, list[Any]]:
        bids = await rig.client.get(f"/v1/drops/{drop}/bids")
        log = await rig.client.get(f"/v1/public/drops/{drop}/log.csv")
        assert bids.status_code == 200 and log.status_code == 200, (bids.text, log.text)
        async with rig.engine.connect() as conn:
            rows = list((await conn.execute(text("SELECT seq, handle, hash FROM bids ORDER BY seq"))).all())
        return bids.json(), log.text, rows

    before = await _read()
    assert (await _rename(rig, a, "Kebede_8")).status_code == 200  # ended: free
    assert await _read() == before
    assert a.handle in before[1] and "Kebede_8" not in before[1]
