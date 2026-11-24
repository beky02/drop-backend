"""B11: `POST /support/cases` (plan §2.4, D10) and the support desk's `GET /admin/support/cases` (D11).

Cases quote the caller's own bid receipts; anyone else's (or an unknown id) gets the same 422. The message may
hold personal data: it is stored on the case only, never in logs, audit rows or the outbox.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text

from app.shared.db import tx
from app.shared.logging import configure_logging
from tests._api import ApiRig
from tests._bidders import Bidder, make_bidders
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests._public_log import RanDrop, log_rig, ran_drop

pytestmark = pytest.mark.slow
URL = "/v1/support/cases"
MESSAGE = "My 3rd bid was charged but the app showed an error. Call me on +251911223344 please."


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _bid_ids(rig: ApiRig, drop: uuid.UUID, user: uuid.UUID) -> list[str]:
    async with rig.engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT id FROM bids WHERE drop_id = :d AND user_id = :u ORDER BY seq"),
            {"d": drop, "u": user},
        )
        return [str(r.id) for r in rows]


async def _post(rig: ApiRig, who: Bidder, body: dict[str, Any], key: uuid.UUID | None = None) -> Any:
    return await rig.client.post(URL, json=body, headers=who.headers(key))


async def _count(rig: ApiRig) -> int:
    async with rig.engine.connect() as conn:
        return int((await conn.execute(text("SELECT count(*) FROM support_cases"))).scalar_one())


async def _ran(rig: ApiRig) -> RanDrop:
    return await ran_drop(rig, bidders=2, bids=4, finish=False)


async def test_create_case_201(rig: ApiRig) -> None:
    ran = await _ran(rig)
    me = ran.bidders[1]
    bids = await _bid_ids(rig, ran.drop_id, me.user_id)
    body = {"category": "BID", "dropId": str(ran.drop_id), "bidIds": bids, "message": MESSAGE}
    resp = await _post(rig, me, body)
    assert resp.status_code == 201, resp.text
    out = resp.json()
    assert set(out) == {"caseId", "createdAt"} and uuid.UUID(out["caseId"]).version == 7
    async with rig.engine.connect() as conn:
        row = (
            await conn.execute(text("SELECT * FROM support_cases WHERE id = :i"), {"i": out["caseId"]})
        ).one()
    assert (row.user_id, row.category, row.drop_id, row.status) == (me.user_id, "BID", ran.drop_id, "OPEN")
    assert [str(b) for b in row.bid_ids] == bids and row.message == MESSAGE
    # the minimal case: a category and a message
    plain = await _post(rig, me, {"category": "ACCOUNT", "message": "I can't change my language"})
    assert plain.status_code == 201, plain.text
    multiline = await _post(rig, me, {"category": "OTHER", "message": "line one\nline two\ttabbed\r\n"})
    assert multiline.status_code == 201, multiline.text


async def test_bid_ids_must_be_the_callers(rig: ApiRig) -> None:
    ran = await _ran(rig)
    me, other = ran.bidders
    theirs = (await _bid_ids(rig, ran.drop_id, other.user_id))[0]
    answers = []
    for bid in (theirs, str(uuid.uuid4())):
        resp = await _post(rig, me, {"category": "BID", "bidIds": [bid], "message": MESSAGE})
        assert resp.status_code == 422, resp.text
        answers.append(resp.json())
    assert answers[0] == answers[1]  # the same answer: no probing of others' receipts
    assert answers[0]["code"] == "VALIDATION" and answers[0]["errors"][0]["loc"] == ["body", "bidIds"]
    mixed = await _post(
        rig,
        me,
        {
            "category": "BID",
            "bidIds": [*await _bid_ids(rig, ran.drop_id, me.user_id), theirs],
            "message": "x",
        },
    )
    assert mixed.status_code == 422
    assert await _count(rig) == 0


async def test_drop_must_match_the_bids(rig: ApiRig) -> None:
    a = await _ran(rig)
    b = await ran_drop(rig, bidders=2, bids=2, finish=False, prefix="Bee")
    async with tx(rig.engine) as conn:  # the same person in both drops: register them in b and bid there too
        await conn.execute(
            text("INSERT INTO registrations (drop_id, user_id) VALUES (:d, :u)"),
            {"d": b.drop_id, "u": a.bidders[0].user_id},
        )
    mine = await _bid_ids(rig, a.drop_id, a.bidders[0].user_id)
    resp = await _post(
        rig, a.bidders[0], {"category": "BID", "dropId": str(b.drop_id), "bidIds": mine, "message": "x"}
    )
    assert resp.status_code == 422 and resp.json()["errors"][0]["loc"] == ["body", "bidIds"]
    assert await _count(rig) == 0


@pytest.mark.parametrize("drop", ["unknown", "draft"])
async def test_unknown_or_draft_drop_422(rig: ApiRig, drop: str) -> None:
    (me,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    if drop == "unknown":
        drop_id = uuid.uuid4()
    else:
        async with tx(rig.engine) as conn:
            drop_id, _ = await insert_drop(conn, await insert_product(conn), status="DRAFT")
    resp = await _post(rig, me, {"category": "OTHER", "dropId": str(drop_id), "message": "x"})
    assert resp.status_code == 422 and resp.json()["errors"][0]["loc"] == ["body", "dropId"]


@pytest.mark.parametrize(
    "body",
    [
        {"category": "BID", "bidIds": [str(uuid.uuid4()) for _ in range(11)], "message": "x"},
        {"category": "BID", "bidIds": ["0192f3a0-0000-7000-8000-000000000001"] * 2, "message": "x"},
        {"category": "BID", "message": ""},
        {"category": "BID", "message": "   \n\t "},
        {"category": "BID", "message": "a\u0000b"},
        {"category": "BID", "message": "ring \u0007"},
        {"category": "BID", "message": "ok \u202e kcuf"},
        {"category": "BID", "message": "an \u2066isolate\u2069"},
        {"category": "BID", "message": "x" * 2001},
        {"category": "BID", "message": "ok", "dropId": None},
        {"category": "BID", "message": "ok", "bidIds": None},
        {"category": "BID", "message": "ok", "extra": 1},
        {"category": "REFUND", "message": "ok"},
        {"category": "BID"},
        {"category": "BID", "message": 5},
        {"category": "BID", "message": "ok", "dropId": "not-a-uuid"},
    ],
    ids=[
        "11-bids", "repeat", "empty", "spaces", "nul", "bell", "rlo", "isolate", "too-long", "null-drop",
        "null-bids",
        "unknown-field", "category", "no-message", "number", "bad-uuid",
    ],
)  # fmt: skip
async def test_bad_bodies_422(rig: ApiRig, body: dict[str, Any]) -> None:
    (me,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    resp = await _post(rig, me, body)
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), resp.text
    assert await _count(rig) == 0


async def test_2000_characters_is_fine(rig: ApiRig) -> None:
    (me,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    assert (await _post(rig, me, {"category": "OTHER", "message": "ሰ" * 2000})).status_code == 201


async def test_same_key_replays(rig: ApiRig) -> None:
    (me,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    key = uuid.uuid4()
    first = await _post(rig, me, {"category": "PAYMENT", "message": MESSAGE}, key)
    second = await _post(rig, me, {"category": "PAYMENT", "message": MESSAGE}, key)
    assert first.status_code == second.status_code == 201 and first.json() == second.json()
    assert await _count(rig) == 1
    async with rig.engine.connect() as conn:  # the stored copy holds no personal data
        stored = (await conn.execute(text("SELECT response_json::text FROM idempotency_keys"))).scalar_one()
    assert "+251" not in stored and "Call me" not in stored


async def test_other_body_same_key_422(rig: ApiRig) -> None:
    (me,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    key = uuid.uuid4()
    assert (await _post(rig, me, {"category": "PAYMENT", "message": "one"}, key)).status_code == 201
    other = await _post(rig, me, {"category": "PAYMENT", "message": "two"}, key)
    assert (other.status_code, other.json()["code"]) == (422, "VALIDATION")
    assert await _count(rig) == 1


@pytest.mark.parametrize("state", ["consent", "suspended"])
async def test_consent_and_status_403(rig: ApiRig, state: str) -> None:
    (me,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    sql = (
        "UPDATE users SET consent_version = 'old' WHERE id = :u"
        if state == "consent"
        else "UPDATE users SET status = 'SUSPENDED' WHERE id = :u"
    )
    async with tx(rig.engine) as conn:
        await conn.execute(text(sql), {"u": me.user_id})
    resp = await _post(rig, me, {"category": "OTHER", "message": "x"})
    expected = "CONSENT_REQUIRED" if state == "consent" else "FORBIDDEN"
    assert (resp.status_code, resp.json()["code"]) == (403, expected)
    assert (await rig.client.post(URL, json={"category": "OTHER", "message": "x"})).status_code == 401


async def test_rate_limited_429(rig: ApiRig) -> None:
    (me,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    for i in range(rig.settings.rate_limit_support_count):
        assert (await _post(rig, me, {"category": "OTHER", "message": f"case {i}"})).status_code == 201
    over = await _post(rig, me, {"category": "OTHER", "message": "one more"})
    assert (over.status_code, over.json()["code"]) == (429, "RATE_LIMITED")
    assert int(over.headers["retry-after"]) >= 1
    assert await _count(rig) == rig.settings.rate_limit_support_count


async def test_message_never_logged_or_audited(rig: ApiRig, capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG", json=True)
    capsys.readouterr()
    ran = await _ran(rig)
    me = ran.bidders[0]
    bids = await _bid_ids(rig, ran.drop_id, me.user_id)
    assert (await _post(rig, me, {"category": "BID", "bidIds": bids, "message": MESSAGE})).status_code == 201
    assert (await _post(rig, me, {"category": "BID", "message": MESSAGE + "\u0000"})).status_code == 422
    out = capsys.readouterr()
    for text_ in ("+251911223344", "911223344", "Call me"):
        assert text_ not in out.out and text_ not in out.err
    async with rig.engine.connect() as conn:
        audit = (
            await conn.execute(text("SELECT coalesce(string_agg(data::text, ' '), '') FROM audit_log"))
        ).scalar_one()
        outbox = (
            await conn.execute(text("SELECT coalesce(string_agg(payload::text, ' '), '') FROM outbox"))
        ).scalar_one()
    assert "Call me" not in audit + outbox and "911223344" not in audit + outbox


# ------------------------------------------------------------------ the support desk (D11)
async def test_admin_list_newest_first_paged(rig: ApiRig) -> None:
    (me,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    async with tx(rig.engine) as conn:  # 101 cases a millisecond apart (the API's limit is per user per hour)
        await conn.execute(
            text(
                "INSERT INTO support_cases (id, user_id, category, message, created_at) "
                "SELECT gen_random_uuid(), :u, 'OTHER', 'case ' || i, "
                "date_trunc('milliseconds', now()) - i * interval '1 millisecond' "
                "FROM generate_series(1, 101) AS i"
            ),
            {"u": me.user_id},
        )
    headers = rig.admin_headers("SUPPORT")
    first = (await rig.client.get("/v1/admin/support/cases", headers=headers)).json()
    assert len(first["items"]) == 100 and first["nextCursor"] is not None
    assert [c["message"] for c in first["items"][:3]] == ["case 1", "case 2", "case 3"]
    second = (
        await rig.client.get(
            "/v1/admin/support/cases", params={"cursor": first["nextCursor"]}, headers=headers
        )
    ).json()
    assert [c["message"] for c in second["items"]] == ["case 101"] and second["nextCursor"] is None
    item = first["items"][0]
    assert item["handle"] == me.handle and item["userId"] == str(me.user_id)
    assert set(item) == {
        "caseId",
        "userId",
        "handle",
        "category",
        "dropId",
        "bidIds",
        "message",
        "status",
        "createdAt",
    }
    bad = await rig.client.get("/v1/admin/support/cases", params={"cursor": "junk!"}, headers=headers)
    assert (bad.status_code, bad.json()["code"]) == (422, "VALIDATION")


@pytest.mark.parametrize(
    ("role", "status"),
    [("SUPPORT", 200), ("OPS", 200), ("ADMIN", 403), ("FINANCE", 403), ("COMPLIANCE", 403)],
)
async def test_admin_list_roles(rig: ApiRig, role: str, status: int) -> None:
    resp = await rig.client.get("/v1/admin/support/cases", headers=rig.admin_headers(role))
    assert resp.status_code == status
    assert (await rig.client.get("/v1/admin/support/cases")).status_code == 401


async def test_admin_list_has_no_msisdn(rig: ApiRig) -> None:
    (me,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    assert (await _post(rig, me, {"category": "OTHER", "message": "no number here"})).status_code == 201
    async with rig.engine.connect() as conn:
        msisdn = (
            await conn.execute(text("SELECT msisdn FROM users WHERE id = :u"), {"u": me.user_id})
        ).scalar_one()
    body = (await rig.client.get("/v1/admin/support/cases", headers=rig.admin_headers("OPS"))).text
    assert msisdn not in body and msisdn[4:] not in body


async def test_admin_list_read_is_logged(rig: ApiRig, capsys: pytest.CaptureFixture[str]) -> None:
    """Security review S2: who read how many users' messages, with ids and counts only."""
    (me,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    assert (
        await _post(rig, me, {"category": "OTHER", "message": "my number is +251911223344"})
    ).status_code == 201
    configure_logging("INFO", json=True)
    capsys.readouterr()
    assert (
        await rig.client.get("/v1/admin/support/cases", headers=rig.admin_headers("SUPPORT"))
    ).status_code == 200
    out = capsys.readouterr().out
    lines = [json.loads(line) for line in out.splitlines() if "admin.support_cases_read" in line]
    assert len(lines) == 1 and lines[0]["rows"] == 1 and lines[0]["paged"] is False and "admin_id" in lines[0]
    assert "911223344" not in out


async def test_emoji_joiner_is_fine(rig: ApiRig) -> None:
    (me,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1)
    assert (
        await _post(rig, me, {"category": "OTHER", "message": "thanks \U0001f469\u200d\U0001f4bb"})
    ).status_code == 201
