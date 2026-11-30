"""B22a: `GET /me/notifications`, `POST /me/notifications/read` and `Me.unreadNotifications` (plan §5 criteria
7–10): newest first in pages of 50, the unread filter and count, the caller's rows only, the cursor, the read
marks (`{ids}`, `{all, upTo}`), the Idempotency-Key, consent, and the contract's shapes.

Rows are written as the worker would (the app role, the database clock); old ones by the superuser with the
triggers off, never by waiting (B13a).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text

from app.modules.notifications.inbox import encode_cursor
from app.shared.db import tx
from app.shared.ids import uuid7
from tests._api import ApiRig
from tests._bidders import Bidder, live_drop, make_bidders
from tests._claims import claims_rig, superuser_sql
from tests._db import DbUrls
from tests._keys import KeySet
from tests._notify import set_user
from tests.contract.test_b05_responses_match_contract import check

pytestmark = pytest.mark.slow

INBOX = "/v1/me/notifications"
READ = "/v1/me/notifications/read"


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _people(rig: ApiRig, n: int) -> list[Bidder]:
    return await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, n, balance_santim=0)


async def _add(
    rig: ApiRig,
    user: Bidder,
    kind: str = "PRIZE_WAITING",
    *,
    drop: uuid.UUID | None = None,
    params: dict[str, Any] | None = None,
    seq: int | None = None,
) -> uuid.UUID:
    """One notice as the worker writes it (a drop of its own unless given)."""
    row, ref = uuid7(), drop or uuid7()
    async with tx(rig.engine) as conn:
        await conn.execute(
            text(
                "INSERT INTO inbox_notifications (id, user_id, drop_id, type, ref_id, params, seq) "
                "VALUES (:id, :u, :d, :t, :d, CAST(:p AS jsonb), :s)"
            ),
            {"id": row, "u": user.user_id, "d": ref, "t": kind, "p": json.dumps(params or {}), "s": seq},
        )
    return row


async def _many(rig: ApiRig, user: Bidder, n: int) -> list[uuid.UUID]:
    return [await _add(rig, user) for _ in range(n)]


def _auth(who: Bidder) -> dict[str, str]:
    return {"Authorization": f"Bearer {who.token}"}


async def _inbox(rig: ApiRig, who: Bidder, **query: Any) -> dict[str, Any]:
    resp = await rig.client.get(INBOX, params=query, headers=_auth(who))
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def _read(rig: ApiRig, who: Bidder, body: Any, key: uuid.UUID | None = None) -> int:
    resp = await rig.client.post(READ, json=body, headers=who.headers(key))
    assert resp.status_code in (204, 422), resp.text
    return resp.status_code


async def _read_at(rig: ApiRig, row: uuid.UUID) -> Any:
    async with rig.engine.connect() as conn:
        sql = "SELECT read_at FROM inbox_notifications WHERE id = :id"
        return (await conn.execute(text(sql), {"id": row})).scalar_one()


def _ids(body: dict[str, Any]) -> list[str]:
    return [item["id"] for item in body["items"]]


# ---------------------------------------------------------------- the list
async def test_the_inbox_lists_newest_first_in_pages(rig: ApiRig) -> None:
    [a] = await _people(rig, 1)
    rows = await _many(rig, a, 55)
    newest_first = [str(r) for r in reversed(rows)]
    first = await _inbox(rig, a)
    assert _ids(first) == newest_first[:50] and first["unreadCount"] == 55
    assert first["nextCursor"] is not None
    second = await _inbox(rig, a, cursor=first["nextCursor"])
    assert _ids(second) == newest_first[50:] and second["nextCursor"] is None
    assert second["unreadCount"] == 55


async def test_unread_filter_and_count(rig: ApiRig) -> None:
    [a] = await _people(rig, 1)
    old, middle, new = await _many(rig, a, 3)
    assert await _read(rig, a, {"ids": [str(middle)]}) == 204
    unread = await _inbox(rig, a, unread="true")
    assert _ids(unread) == [str(new), str(old)] and unread["unreadCount"] == 2
    everything = await _inbox(rig, a)
    assert _ids(everything) == [str(new), str(middle), str(old)] and everything["unreadCount"] == 2
    assert [item["readAt"] is None for item in everything["items"]] == [True, False, True]
    # a cursor from the other filter
    other = encode_cursor(False, (await _created(rig, new)), new)
    resp = await rig.client.get(INBOX, params={"unread": "true", "cursor": other}, headers=_auth(a))
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"


async def _created(rig: ApiRig, row: uuid.UUID) -> Any:
    async with rig.engine.connect() as conn:
        sql = "SELECT created_at FROM inbox_notifications WHERE id = :id"
        return (await conn.execute(text(sql), {"id": row})).scalar_one()


async def test_only_the_callers_rows(rig: ApiRig) -> None:
    a, b = await _people(rig, 2)
    mine = await _add(rig, a)
    theirs = await _add(rig, b)
    assert _ids(await _inbox(rig, a)) == [str(mine)]
    assert await _read(rig, a, {"ids": [str(theirs)]}) == 204  # someone else's id is ignored
    assert await _read(rig, a, {"all": True, "upTo": str(theirs)}) == 204  # and marks nothing as upTo
    assert await _read_at(rig, theirs) is None and await _read_at(rig, mine) is None
    assert (await _inbox(rig, b))["unreadCount"] == 1


UNREAD_CURSOR = encode_cursor(True, datetime(2026, 12, 1, tzinfo=UTC), uuid.UUID(int=7))


@pytest.mark.parametrize("cursor", ["not a cursor", "A" * 201, UNREAD_CURSOR])  # the last: the other filter's
async def test_bad_cursors_are_422(rig: ApiRig, cursor: str) -> None:
    [a] = await _people(rig, 1)
    resp = await rig.client.get(INBOX, params={"cursor": cursor}, headers=_auth(a))
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"


async def test_the_inbox_needs_a_session(rig: ApiRig) -> None:
    assert (await rig.client.get(INBOX)).status_code == 401
    resp = await rig.client.post(
        READ, json={"ids": [str(uuid7())]}, headers={"Idempotency-Key": str(uuid7())}
    )
    assert resp.status_code == 401


async def test_rows_past_90_days_are_hidden(rig: ApiRig, clean_db: DbUrls) -> None:
    [a] = await _people(rig, 1)
    old, kept = await _many(rig, a, 2)
    await superuser_sql(
        clean_db.admin,
        "UPDATE inbox_notifications SET created_at = created_at - interval '2161 hours' WHERE id = :id",
        {"id": old},
    )
    body = await _inbox(rig, a)
    assert _ids(body) == [str(kept)] and body["unreadCount"] == 1
    assert await _read(rig, a, {"ids": [str(old)]}) == 204
    assert await _read_at(rig, old) is None  # gone for the inbox: not marked either
    assert await _read(rig, a, {"all": True, "upTo": str(old)}) == 204
    assert await _read_at(rig, kept) is None  # an expired upTo marks nothing


# ---------------------------------------------------------------- the marks
async def test_read_by_ids(rig: ApiRig) -> None:
    [a] = await _people(rig, 1)
    one, two, three = await _many(rig, a, 3)
    assert await _read(rig, a, {"ids": [str(one), str(three), str(uuid7())]}) == 204  # an unknown id too
    assert [await _read_at(rig, r) is None for r in (one, two, three)] == [False, True, False]


async def test_read_all_up_to_keeps_later_rows_unread(rig: ApiRig) -> None:
    [a] = await _people(rig, 1)
    one, two = await _many(rig, a, 2)
    seen = _ids(await _inbox(rig, a))[0]  # the newest the client has seen
    assert seen == str(two)
    later = await _add(rig, a)  # arrives after the user looked
    assert await _read(rig, a, {"all": True, "upTo": seen}) == 204
    assert [await _read_at(rig, r) is None for r in (one, two, later)] == [False, False, True]
    assert (await _inbox(rig, a))["unreadCount"] == 1


async def test_a_foreign_up_to_marks_nothing(rig: ApiRig) -> None:
    [a] = await _people(rig, 1)
    rows = await _many(rig, a, 2)
    assert await _read(rig, a, {"all": True, "upTo": str(uuid7())}) == 204
    assert [await _read_at(rig, r) for r in rows] == [None, None]


async def test_a_replay_changes_nothing_more(rig: ApiRig) -> None:
    [a] = await _people(rig, 1)
    outbid = await _add(rig, a, "OUTBID", params={"handle": "Abebe_1", "nextFeeSantim": 300}, seq=2)
    key = uuid7()
    body = {"ids": [str(outbid)]}
    assert await _read(rig, a, body, key) == 204
    async with tx(rig.engine) as conn:  # the worker moves it forward: unread again
        await conn.execute(
            text(
                "UPDATE inbox_notifications SET seq = 3, created_at = date_trunc('milliseconds', "
                "clock_timestamp()), read_at = NULL WHERE id = :id"
            ),
            {"id": outbid},
        )
    assert await _read(rig, a, body, key) == 204  # the stored answer
    assert await _read_at(rig, outbid) is None
    reused = await rig.client.post(READ, json={"ids": [str(uuid7())]}, headers=a.headers(key))
    assert reused.status_code == 422  # the same key with another body


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"ids": []},
        {"ids": ["x"]},
        {"all": False, "upTo": str(uuid.UUID(int=1))},
        {"all": 1, "upTo": str(uuid.UUID(int=1))},
        {"all": True},
        {"all": True, "upTo": str(uuid.UUID(int=1)), "ids": [str(uuid.UUID(int=2))]},
        None,
    ],
)
async def test_read_bodies_are_exact(rig: ApiRig, body: Any) -> None:
    [a] = await _people(rig, 1)
    resp = await rig.client.post(READ, json=body, headers=a.headers())
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION"


@pytest.mark.parametrize("value", [1, 1.0, "true"], ids=repr)
async def test_a_true_must_be_a_json_true(rig: ApiRig, value: Any) -> None:
    """B22g: `all` is `AckTrue`: 1 and 1.0 equal True in Python, not in JSON. Nothing is marked."""
    [a] = await _people(rig, 1)
    row = await _add(rig, a)
    key = uuid.uuid4()
    resp = await rig.client.post(READ, json={"all": value, "upTo": str(row)}, headers=a.headers(key))
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")
    assert await _read_at(rig, row) is None
    # the same key with a JSON true: the 422 kept nothing under it (security review NIT 5)
    assert await _read(rig, a, {"all": True, "upTo": str(row)}, key) == 204
    assert await _read_at(rig, row) is not None


async def test_read_needs_consent(rig: ApiRig) -> None:
    [a] = await _people(rig, 1)
    row = await _add(rig, a)
    await set_user(rig.engine, a.user_id, consent_version="2000-01-01")
    resp = await rig.client.post(READ, json={"ids": [str(row)]}, headers=a.headers())
    assert resp.status_code == 403 and resp.json()["code"] == "CONSENT_REQUIRED"
    assert _ids(await _inbox(rig, a)) == [str(row)]  # reading still works (a read, like /me)


async def test_a_suspended_account_is_403(rig: ApiRig) -> None:
    """Security-privacy M1: both routes refuse a suspended account (the session dependency checks it)."""
    [a] = await _people(rig, 1)
    row = await _add(rig, a)
    await set_user(rig.engine, a.user_id, status="SUSPENDED")
    listed = await rig.client.get(INBOX, headers=_auth(a))
    assert listed.status_code == 403 and listed.json()["code"] == "FORBIDDEN"
    marked = await rig.client.post(READ, json={"ids": [str(row)]}, headers=a.headers())
    assert marked.status_code == 403 and marked.json()["code"] == "FORBIDDEN"
    assert await _read_at(rig, row) is None


async def test_read_marks_are_rate_limited(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> None:
    """Security-privacy M1: the marks share the `/me/*` write limit, checked before any transaction."""
    async with claims_rig(clean_db, telebirr_keys, redis_url, rate_limit_me_writes_count=1) as rig:
        [a] = await _people(rig, 1)
        one, two = await _many(rig, a, 2)
        assert await _read(rig, a, {"ids": [str(one)]}) == 204
        limited = await rig.client.post(READ, json={"ids": [str(two)]}, headers=a.headers())
        assert limited.status_code == 429 and limited.json()["code"] == "RATE_LIMITED"
        assert int(limited.headers["Retry-After"]) >= 1
        assert await _read_at(rig, two) is None


async def test_me_counts_unread_notifications(rig: ApiRig) -> None:
    [a] = await _people(rig, 1)

    async def unread() -> int:
        resp = await rig.client.get("/v1/me", headers=_auth(a))
        assert resp.status_code == 200, resp.text
        value = resp.json()["unreadNotifications"]
        assert isinstance(value, int)
        return value

    assert await unread() == 0
    rows = await _many(rig, a, 3)
    assert await unread() == 3
    assert await _read(rig, a, {"ids": [str(rows[0])]}) == 204
    assert await unread() == 2 == (await _inbox(rig, a))["unreadCount"]


# ---------------------------------------------------------------- the contract
async def test_inbox_matches_the_contract(rig: ApiRig, contract: dict[str, Any]) -> None:
    seen: set[str] = set()
    drop = await live_drop(rig.engine)
    [a] = await _people(rig, 1)
    await _add(rig, a, "OUTBID", drop=drop, params={"handle": "Abebe_1", "nextFeeSantim": None}, seq=4)
    await _add(rig, a, "PRIZE_WAITING", drop=drop)
    await _add(rig, a, "WINNER_ANNOUNCED", drop=drop, params={"handle": "Abebe_1"})
    await _add(rig, a, "DROP_CANCELLED", drop=drop, params={"amountSantim": 1200})
    await _add(rig, a, "DROP_STARTING", drop=drop, params={"startAt": "2026-12-01T17:00:00.000Z"})  # B22c
    resp = await rig.client.get(INBOX, headers=_auth(a))
    check(contract, "GET", "/me/notifications", resp, seen)
    items = resp.json()["items"]
    async with rig.engine.connect() as conn:
        code = (await conn.execute(text("SELECT code FROM drops WHERE id = :d"), {"d": drop})).scalar_one()
    assert {(i["dropId"], i["dropCode"]) for i in items} == {(str(drop), code)}
    assert all(isinstance(i["productName"], str) for i in items)
    assert [i["params"] for i in items] == [
        {"startAt": "2026-12-01T17:00:00.000Z"},
        {"amountSantim": 1200},
        {"handle": "Abebe_1"},
        {},
        {"handle": "Abebe_1", "nextFeeSantim": None},  # a null fee is sent, not left out
    ]
    bad = await rig.client.get(INBOX, params={"cursor": "x"}, headers=_auth(a))
    check(contract, "GET", "/me/notifications", bad, seen)
    check(contract, "GET", "/me/notifications", await rig.client.get(INBOX), seen)
    marked = await rig.client.post(READ, json={"all": True, "upTo": items[0]["id"]}, headers=a.headers())
    check(contract, "POST", "/me/notifications/read", marked, seen)
    refused = await rig.client.post(READ, json={}, headers=a.headers())
    check(contract, "POST", "/me/notifications/read", refused, seen)
    check(contract, "GET", "/me", await rig.client.get("/v1/me", headers=_auth(a)), seen)
    assert seen >= {
        "GET /me/notifications 200",
        "GET /me/notifications 422 VALIDATION",
        "GET /me/notifications 401 UNAUTHENTICATED",
        "POST /me/notifications/read 204",
        "POST /me/notifications/read 422 VALIDATION",
        "GET /me 200",
    }
