"""B22f (plan §4): the inbox's CLAIM_UPDATE and DEMO_CREDIT rows.

- **CLAIM_UPDATE** `{status}`: one row to the winner per change of `Claim.status` after the award, whoever
  made it (the winner, the call desk, the admin, the 14-day job), in the change's transaction; none for a
  write that keeps the status, a refusal, a replayed request or a second run of the job. The status only: no
  name, phone, slot or proof in any row (every row is read whole).
- **DEMO_CREDIT** `{amountSantim}`: one row per demo credit (sign-up's, an admin's), `drop_id` NULL, its
  reference the credit's; none for a replay, a refusal or a sign-up without demo money.
- `GET /me/notifications` serves both as the contract's `Notification`.

Awards are made the way production makes them (`tests._claims.awarded_drop`); old times by the superuser with
the triggers off (`attempts_back`, `deadline_passed`), never by waiting (B13a). No clock bound here: order is
read from the rows' `createdAt`.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.admin import users_router
from app.modules.auth import signup as signup_module
from app.modules.claims import router as claims_router
from app.modules.claims.interface import forfeit_expired
from app.modules.notifications.interface import demo_credit_row
from app.shared.config import Settings
from app.shared.errors import ErrorCode, ProblemError
from tests._api import ApiRig
from tests._claims import (
    OTHER,
    PHONE,
    PROOF,
    SLOT,
    Awarded,
    as_phone_account,
    attempt,
    attempt_raw,
    attempts_back,
    awarded_drop,
    callback,
    claim,
    claims_rig,
    deadline_passed,
    patch,
    patch_raw,
)
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet
from tests._signup import signup, signup_body, signup_token
from tests.contract.test_b05_responses_match_contract import check
from tools.admin_token import DEV_ADMIN_ID

pytestmark = pytest.mark.slow

COLUMNS = {"id", "user_id", "drop_id", "type", "ref_id", "params", "seq", "created_at", "read_at"}
NAME = "Almaz Tesfaye"  # a typed recipient name (B23d)
NOTE = "spoke to Almaz at the Bole office"  # an attempt's note
REASON = "Kebede declined the prize"  # a forfeit's reason
LATER_SLOT = {"at": "2026-12-02T15:30:00.000Z", "place": "Piassa, the blue gate"}
INBOX = "/v1/me/notifications"


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url, push_mode="mock") as api:
        yield api


async def _rows(rig: ApiRig, kind: str, **where: Any) -> list[Any]:
    """Every row of `kind` (and `where`), read whole, oldest first: only the contract's columns, and `params`
    only the type's own key."""
    clauses = "".join(f" AND {k} = :{k}" for k in where)
    async with rig.engine.connect() as conn:
        rows = list(
            await conn.execute(
                text(
                    f"SELECT * FROM inbox_notifications WHERE type = :kind{clauses} ORDER BY created_at, id"
                ),
                {"kind": kind, **where},
            )
        )
    key = {"CLAIM_UPDATE": "status", "DEMO_CREDIT": "amountSantim"}[kind]
    for r in rows:
        assert set(r._mapping) == COLUMNS
        assert set(r.params) == {key}
        assert r.seq is None and r.read_at is None
    return rows


async def _statuses(rig: ApiRig, won: Awarded) -> list[str]:
    rows = await _rows(rig, "CLAIM_UPDATE", drop_id=won.drop_id)
    assert {r.user_id for r in rows} <= {won.winner.user_id}  # the winner's only
    assert len({r.ref_id for r in rows}) == len(rows) and won.drop_id not in {r.ref_id for r in rows}
    return [r.params["status"] for r in rows]


async def _status_now(rig: ApiRig, won: Awarded) -> str:
    resp = await rig.client.get(won.url(), headers=won.winner.headers())
    assert resp.status_code == 200, resp.text
    status: str = resp.json()["status"]
    return status


async def _attempt(rig: ApiRig, won: Awarded, outcome: str, key: uuid.UUID) -> httpx.Response:
    return await rig.client.post(
        f"/v1/admin/claims/{won.drop_id}/attempts",
        json={"outcome": outcome},
        headers=rig.admin_headers(key=key),
    )


async def _patch(rig: ApiRig, won: Awarded, body: dict[str, Any], key: uuid.UUID) -> httpx.Response:
    return await rig.client.patch(
        f"/v1/admin/claims/{won.drop_id}", json=body, headers=rig.admin_headers(key=key)
    )


async def _credit(
    rig: ApiRig, user_id: uuid.UUID, amount: int = 5000, key: uuid.UUID | None = None
) -> httpx.Response:
    return await rig.client.post(
        f"/v1/admin/users/{user_id}/test-credit",
        json={"amountSantim": amount, "reason": "demo account for the pilot"},
        headers=rig.admin_headers(key=key),
    )


async def _ledger(engine: AsyncEngine, user_id: uuid.UUID) -> list[Any]:
    async with engine.connect() as conn:
        sql = text("SELECT * FROM ledger_entries WHERE user_id = :u ORDER BY wallet_version")
        return list((await conn.execute(sql, {"u": user_id})).all())


async def _busy(*args: Any, **kwargs: Any) -> None:
    raise ProblemError(ErrorCode.INTERNAL, 503, "busy", retry_after=1)


# ---------------------------------------------------------------- CLAIM_UPDATE (plan D1)
async def test_claim_updates_follow_the_delivery_path(rig: ApiRig, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    won = await awarded_drop(rig, losers=1)
    assert await _statuses(rig, won) == []  # the award itself is PRIZE_WAITING's
    assert (await claim(rig, won)).status_code == 200  # → DETAILS_CONFIRMED
    await attempt(rig, won, "REACHED")  # → CALLING
    await attempt(rig, won, "BUSY")  # CALLING, unchanged
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": LATER_SLOT})  # a new slot, unchanged
    await attempt(rig, won, "REACHED")  # a call during a delivery: logged, unchanged
    await patch(rig, won, {"status": "OUT_FOR_DELIVERY"})
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})  # back: the same status again
    await patch(rig, won, {"status": "OUT_FOR_DELIVERY"})
    await patch(rig, won, {"status": "DELIVERED", "proof": PROOF})
    assert await _statuses(rig, won) == [
        "DETAILS_CONFIRMED",
        "CALLING",
        "DELIVERY_AGREED",
        "OUT_FOR_DELIVERY",
        "DELIVERY_AGREED",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]
    rows = await _rows(rig, "CLAIM_UPDATE")
    assert {(r.user_id, r.drop_id) for r in rows} == {
        (won.winner.user_id, won.drop_id)
    }  # nothing to the loser
    assert [r.created_at for r in rows] == sorted(r.created_at for r in rows)


async def test_the_winners_own_changes_write_rows(rig: ApiRig) -> None:
    won = await awarded_drop(rig, losers=0)
    assert (await callback(rig, won)).status_code == 409  # UNCLAIMED: confirm first; refused, no row
    assert (await claim(rig, won)).status_code == 200  # → DETAILS_CONFIRMED
    assert (await claim(rig, won, OTHER)).status_code == 200  # a new number only: unchanged
    assert (await callback(rig, won)).status_code == 200  # a call is already due: unchanged
    await attempt(rig, won, "NO_ANSWER")  # → CALLING
    assert (await callback(rig, won)).status_code == 200  # → CALLBACK_REQUESTED
    assert (await callback(rig, won)).status_code == 200  # unchanged
    assert await _statuses(rig, won) == ["DETAILS_CONFIRMED", "CALLING", "CALLBACK_REQUESTED"]


async def test_unreachable_and_a_new_number(rig: ApiRig, clean_db: DbUrls) -> None:
    won = await awarded_drop(rig, losers=0)
    await claim(rig, won)
    await attempt(rig, won, "WRONG_NUMBER")  # → UNREACHABLE at once
    await attempt(rig, won, "NO_ANSWER")  # still UNREACHABLE: unchanged
    assert (
        await claim(rig, won, OTHER)
    ).status_code == 200  # a new number: → CALLBACK_REQUESTED (a new round)
    await attempt(rig, won, "NO_ANSWER")  # → CALLING
    await attempts_back(clean_db.admin, won.drop_id, timedelta(hours=2))
    await attempt(rig, won, "NO_ANSWER")  # the 2 h rule: → UNREACHABLE
    assert await _statuses(rig, won) == [
        "DETAILS_CONFIRMED",
        "UNREACHABLE",
        "CALLBACK_REQUESTED",
        "CALLING",
        "UNREACHABLE",
    ]


async def test_an_admin_forfeit_writes_a_row(rig: ApiRig) -> None:
    unclaimed = await awarded_drop(rig, losers=0, prefix="Unclaimed")
    await patch(rig, unclaimed, {"status": "FORFEITED", "reason": "winner is on the staff list"})
    claimed = await awarded_drop(rig, losers=0, prefix="Claimed")
    await claim(rig, claimed)
    await patch(rig, claimed, {"status": "FORFEITED", "reason": "winner declined the prize"})
    again = await patch_raw(rig, claimed, {"status": "FORFEITED", "reason": "winner declined the prize"})
    assert again.status_code == 409  # final: refused, no row
    assert await _statuses(rig, unclaimed) == ["FORFEITED"]  # no claim row: UNCLAIMED → FORFEITED
    assert await _statuses(rig, claimed) == ["DETAILS_CONFIRMED", "FORFEITED"]


async def test_the_forfeit_job_writes_one_row(rig: ApiRig, clean_db: DbUrls) -> None:
    unclaimed = await awarded_drop(rig, losers=0, prefix="Unclaimed")
    unreachable = await awarded_drop(rig, losers=0, prefix="Unreachable")
    await claim(rig, unreachable)
    await attempt(rig, unreachable, "WRONG_NUMBER")
    waiting = await awarded_drop(rig, losers=0, prefix="Waiting")
    await claim(rig, waiting)  # DETAILS_CONFIRMED: waiting for our call, never forfeited by the job
    for won in (unclaimed, unreachable, waiting):
        await deadline_passed(clean_db.admin, won.drop_id)
    assert await forfeit_expired(rig.engine) == 2
    assert await forfeit_expired(rig.engine) == 0  # a second run changes nothing and writes nothing
    assert await _statuses(rig, unclaimed) == ["FORFEITED"]
    assert await _statuses(rig, unreachable) == ["DETAILS_CONFIRMED", "UNREACHABLE", "FORFEITED"]
    assert await _statuses(rig, waiting) == ["DETAILS_CONFIRMED"]


async def test_a_replay_writes_no_second_claim_row(rig: ApiRig, clean_db: DbUrls) -> None:
    """Each replay comes after a later change that a re-run would undo with a row of its own: the stored
    answer comes back and nothing runs again."""
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    won = await awarded_drop(rig, losers=0)
    claim_key, call_key, back_key, ship_key = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    assert (await claim(rig, won, key=claim_key)).status_code == 200  # → DETAILS_CONFIRMED
    assert (await _attempt(rig, won, "REACHED", call_key)).status_code == 200  # → CALLING
    back = await rig.client.post(won.url("/callback"), headers=won.winner.headers(key=back_key))
    assert back.status_code == 200  # → CALLBACK_REQUESTED
    replayed = await _attempt(rig, won, "REACHED", call_key)  # a re-run would make it CALLING
    assert (replayed.status_code, replayed.json()["status"]) == (200, "CALLING")  # the stored answer
    assert await _status_now(rig, won) == "CALLBACK_REQUESTED"
    await attempt(rig, won, "REACHED")  # → CALLING
    replayed = await rig.client.post(won.url("/callback"), headers=won.winner.headers(key=back_key))
    assert (replayed.status_code, replayed.json()["status"]) == (200, "CALLBACK_REQUESTED")
    assert (await claim(rig, won, key=claim_key)).json()["status"] == "DETAILS_CONFIRMED"
    assert await _status_now(rig, won) == "CALLING"
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    assert (await _patch(rig, won, {"status": "OUT_FOR_DELIVERY"}, ship_key)).status_code == 200
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": LATER_SLOT})
    replayed = await _patch(rig, won, {"status": "OUT_FOR_DELIVERY"}, ship_key)  # a re-run would ship it
    assert (replayed.status_code, replayed.json()["status"]) == (200, "OUT_FOR_DELIVERY")
    assert await _status_now(rig, won) == "DELIVERY_AGREED"
    assert await _statuses(rig, won) == [
        "DETAILS_CONFIRMED",
        "CALLING",
        "CALLBACK_REQUESTED",
        "CALLING",
        "DELIVERY_AGREED",
        "OUT_FOR_DELIVERY",
        "DELIVERY_AGREED",
    ]


async def test_a_refused_change_writes_no_row(rig: ApiRig, clean_db: DbUrls) -> None:
    won = await awarded_drop(rig, losers=0)
    await claim(rig, won)
    resp = await patch_raw(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})  # nobody called yet
    assert (resp.status_code, resp.json()["code"]) == (409, "INVALID_STATE")
    await deadline_passed(clean_db.admin, won.drop_id)
    late = await claim(rig, won, OTHER)
    assert (late.status_code, late.json()["code"]) == (409, "INVALID_STATE")  # the deadline passed
    assert await _statuses(rig, won) == ["DETAILS_CONFIRMED"]


async def test_a_failed_change_takes_its_row_with_it(rig: ApiRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The row is written in the change's transaction: an error after it (the audit row comes last) rolls both
    back."""
    won = await awarded_drop(rig, losers=0)
    with monkeypatch.context() as patched:
        patched.setattr(claims_router, "audit_write", _busy)
        assert (await claim(rig, won)).status_code == 503
    assert await _status_now(rig, won) == "UNCLAIMED"
    assert await _statuses(rig, won) == []
    assert (await claim(rig, won)).status_code == 200
    assert await _statuses(rig, won) == ["DETAILS_CONFIRMED"]


async def test_claim_rows_hold_no_personal_field(rig: ApiRig, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    won = await awarded_drop(rig, losers=0)
    await as_phone_account(rig, won)  # a typed name (B23d): it lives on the claim row
    assert (await claim(rig, won, name=NAME)).status_code == 200
    await attempt(rig, won, "WRONG_NUMBER")
    assert (await claim(rig, won, OTHER, name="Almaz T. Haile")).status_code == 200
    noted = await attempt_raw(rig, won, "REACHED", note=NOTE)  # the call desk's free text
    assert noted.status_code == 200, noted.text
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    await patch(rig, won, {"status": "OUT_FOR_DELIVERY"})
    await patch(rig, won, {"status": "DELIVERED", "proof": PROOF})
    declined = await awarded_drop(rig, losers=0, prefix="Declined")
    await patch(rig, declined, {"status": "FORFEITED", "reason": REASON})  # the admin's free text
    async with rig.engine.connect() as conn:
        msisdn = (
            await conn.execute(text("SELECT msisdn FROM users WHERE id = :u"), {"u": won.winner.user_id})
        ).scalar_one()
        rows = list(await conn.execute(text("SELECT * FROM inbox_notifications")))
    assert len(rows) == 8 and {r.type for r in rows} == {"CLAIM_UPDATE"}
    whole = json.dumps([dict(r._mapping) for r in rows], default=str, ensure_ascii=False)
    number = str(msisdn)
    for secret in (PHONE, PHONE[4:], OTHER, OTHER[4:], number, number[4:], NAME, "Haile", str(SLOT["place"]),
                   str(PROOF["photoUrl"]), str(DEV_ADMIN_ID), NOTE, "Kebede"):  # fmt: skip
        assert secret not in whole
    assert all(r.params == {"status": r.params["status"]} for r in rows)


# ---------------------------------------------------------------- DEMO_CREDIT (plan D4)
async def test_an_admin_credit_writes_one_row(rig: ApiRig) -> None:
    user = await rig.user_id(await rig.consented_session())
    key = uuid.uuid4()
    first = await _credit(rig, user, 5000, key)
    again = await _credit(rig, user, 5000, key)  # the same key: the stored answer
    assert (first.status_code, again.status_code) == (200, 200), first.text
    assert (await _credit(rig, user, 2500)).status_code == 200  # another credit, another row
    entries = await _ledger(rig.engine, user)
    rows = await _rows(rig, "DEMO_CREDIT")
    assert [(r.user_id, r.drop_id, r.params["amountSantim"]) for r in rows] == [
        (user, None, 5000),
        (user, None, 2500),
    ]
    assert [r.ref_id for r in rows] == [e.ref_id for e in entries]  # the credit's reference
    assert str(entries[0].id) == first.json()["entryId"]


async def test_an_admin_credit_refused_writes_no_row(
    rig: ApiRig, monkeypatch: pytest.MonkeyPatch, migrator_engine: AsyncEngine
) -> None:
    user = await rig.user_id(await rig.consented_session())
    written: list[int] = []

    async def counted(*args: Any, **kwargs: Any) -> int:
        written.append(await demo_credit_row(*args, **kwargs))
        return written[-1]

    with monkeypatch.context() as patched:  # the row is written, then the audit row fails: both rolled back
        patched.setattr(users_router, "demo_credit_row", counted)
        patched.setattr(users_router, "audit_write", _busy)
        assert (await _credit(rig, user, 100)).status_code == 503
    assert written == [1]
    with monkeypatch.context() as patched:  # production: refused before any transaction
        patched.setattr(Settings, "demo_money", property(lambda self: False))
        assert (await _credit(rig, user, 100)).status_code == 409
    async with migrator_engine.begin() as conn:  # the database says production: 0001's guard refuses it
        await conn.execute(text("UPDATE deployment SET env = 'production'"))
    try:
        refused = await _credit(rig, user, 100)
        assert (refused.status_code, refused.json()["code"]) == (409, "FLAG_OFF")
    finally:
        async with migrator_engine.begin() as conn:
            await conn.execute(text("DELETE FROM deployment"))
            await conn.execute(text("INSERT INTO deployment (env) VALUES ('test')"))
    assert await _ledger(rig.engine, user) == [] and await _rows(rig, "DEMO_CREDIT") == []
    assert (await _credit(rig, user, 100_000)).status_code == 200  # at the cap
    over = await _credit(rig, user, 100)
    assert (over.status_code, over.json()["code"]) == (409, "BALANCE_CAP")
    assert [r.params["amountSantim"] for r in await _rows(rig, "DEMO_CREDIT")] == [100_000]
    assert len(await _ledger(rig.engine, user)) == 1


async def test_signup_credit_writes_one_row(rig: ApiRig) -> None:
    token, key = await signup_token(rig), uuid.uuid4()
    first = await signup(rig, signup_body(token), key)
    again = await signup(rig, signup_body(token), key)  # a lost 201 asked again: a new session, no new credit
    assert (first.status_code, again.status_code) == (201, 201), again.text
    user = await rig.user_id(again.json())
    [row] = await _rows(rig, "DEMO_CREDIT")
    assert (row.user_id, row.drop_id, row.ref_id, row.params) == (user, None, user, {"amountSantim": 100_000})
    [entry] = await _ledger(rig.engine, user)
    assert entry.ref_id == row.ref_id


async def test_a_failed_signup_takes_its_row_with_it(rig: ApiRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """The row is written in sign-up's transaction, before its audit rows: an error there rolls back the
    account, the credit and the row; the token stays live and a second try writes one row."""
    token = await signup_token(rig)
    written: list[int] = []

    async def counted(*args: Any, **kwargs: Any) -> int:
        written.append(await demo_credit_row(*args, **kwargs))
        return written[-1]

    with monkeypatch.context() as patched:
        patched.setattr(signup_module, "demo_credit_row", counted)
        patched.setattr(signup_module, "audit_write", _busy)
        assert (await signup(rig, signup_body(token))).status_code == 503
    assert written == [1]
    assert await _rows(rig, "DEMO_CREDIT") == []
    resp = await signup(rig, signup_body(token))
    assert resp.status_code == 201, resp.text
    [row] = await _rows(rig, "DEMO_CREDIT")
    assert row.user_id == await rig.user_id(resp.json())


async def test_no_signup_credit_no_row(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> None:
    async with claims_rig(clean_db, telebirr_keys, redis_url, signup_test_credit_santim=0) as rig:
        resp = await signup(rig, signup_body(await signup_token(rig)))
        assert resp.status_code == 201, resp.text
        await rig.consented_session()  # a telebirr login: no demo money either
        assert await _rows(rig, "DEMO_CREDIT") == []


# ---------------------------------------------------------------- the contract
async def test_the_inbox_serves_both_types_as_the_contract_says(
    rig: ApiRig, contract: dict[str, Any]
) -> None:
    seen: set[str] = set()
    won = await awarded_drop(rig, losers=0)
    await claim(rig, won)
    assert (await _credit(rig, won.winner.user_id, 1000)).status_code == 200
    resp = await rig.client.get(INBOX, headers={"Authorization": f"Bearer {won.winner.token}"})
    check(contract, "GET", "/me/notifications", resp, seen)
    body = resp.json()
    assert body["unreadCount"] == 2
    credit, update = body["items"]  # newest first
    assert credit["type"] == "DEMO_CREDIT" and credit["params"] == {"amountSantim": 1000}
    assert (credit["dropId"], credit["dropCode"], credit["productName"], credit["readAt"]) == (None,) * 4
    assert update["type"] == "CLAIM_UPDATE" and update["params"] == {"status": "DETAILS_CONFIRMED"}
    assert update["dropId"] == str(won.drop_id) and update["dropCode"].startswith("DR-")
    assert update["productName"] and update["readAt"] is None
