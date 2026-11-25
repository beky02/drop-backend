"""B05 read API: `GET /drops`, `GET /drops/{id}`, `GET /drops/{id}/me`, `GET /drops/{id}/share`."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.clock import DEFAULT_PHASES
from app.core.fees import DEFAULT_LADDER_SANTIM
from app.shared.db import tx
from tests._api import ApiRig
from tests._drops import IMAGE, insert_drop, insert_product, move_status

pytestmark = pytest.mark.slow


async def _set_status(
    api: ApiRig, drop_id: uuid.UUID | str, status: str, leader: uuid.UUID | None = None
) -> None:
    """Move a drop where the engine would, through real transitions (B07 status guard): anything past
    SCHEDULED gets a start and a deadline on the way through LIVE."""
    async with tx(api.engine) as conn:
        if status != "SCHEDULED":
            await move_status(conn, uuid.UUID(str(drop_id)), status)
        await conn.execute(
            text("UPDATE drops SET leader_user_id = :leader WHERE id = :id"),
            {"id": drop_id, "leader": leader},
        )


async def _list(api: ApiRig, status: str, headers: dict[str, str] | None = None, **params: str) -> Any:
    return await api.client.get("/v1/drops", params={"status": status, **params}, headers=headers or {})


async def _raw_drops(api: ApiRig, n: int, *, status: str = "SCHEDULED", fee: int = 0) -> list[uuid.UUID]:
    async with tx(api.engine) as conn:
        product = await insert_product(conn)
        out = []
        for i in range(n):
            drop_id, _ = await insert_drop(
                conn, product, status=status, start_in=timedelta(hours=1, minutes=i), entry_fee_santim=fee
            )
            out.append(drop_id)
    return out


async def test_list_buckets(api: ApiRig) -> None:
    upcoming = await api.scheduled_drop(entry_fee_santim=0)
    draft = await api.create_drop(await api.drop_body(entry_fee_santim=0))
    live = await api.scheduled_drop()
    paused = await api.scheduled_drop()
    awarded = await api.scheduled_drop()
    cancelled = await api.scheduled_drop()
    postponed = await api.scheduled_drop()
    winner = await api.user_id(await api.consented_session())
    await _set_status(api, live, "LIVE")
    await _set_status(api, paused, "PAUSED")
    await _set_status(api, awarded, "AWARDED", leader=winner)
    await _set_status(api, cancelled, "CANCELLED")
    await _set_status(api, postponed, "POSTPONED")

    async def ids(status: str) -> list[str]:
        resp = await _list(api, status)
        assert resp.status_code == 200, resp.text
        assert resp.json()["nextCursor"] is None
        return [d["id"] for d in resp.json()["items"]]

    assert set(await ids("upcoming")) == {str(upcoming)}
    assert set(await ids("live")) == {str(live), str(paused)}
    # B07: POSTPONED is final, listed with the other final statuses
    assert set(await ids("results")) == {str(awarded), str(cancelled), str(postponed)}
    every = set(await ids("upcoming")) | set(await ids("live")) | set(await ids("results"))
    assert draft["id"] not in every
    results = (await _list(api, "results")).json()["items"]
    by_id = {d["id"]: d for d in results}
    me = await api.me(await api.consented_session())
    assert by_id[str(awarded)]["winnerHandle"] == me["handle"]
    assert by_id[str(cancelled)]["winnerHandle"] is None


async def test_list_order_and_pagination_cursor(api: ApiRig) -> None:
    drops = await _raw_drops(api, 25)
    first = await _list(api, "upcoming")
    page1 = first.json()
    assert len(page1["items"]) == 20 and page1["nextCursor"]
    second = await _list(api, "upcoming", cursor=page1["nextCursor"])
    page2 = second.json()
    assert len(page2["items"]) == 5 and page2["nextCursor"] is None
    assert [d["id"] for d in page1["items"] + page2["items"]] == [str(d) for d in drops]  # soonest first
    for d in drops[:12]:
        await _set_status(api, d, "CLOSED")
    results = (await _list(api, "results")).json()["items"]
    assert [d["id"] for d in results] == [str(d) for d in reversed(drops[:12])]  # newest start first


def _cursor(payload: dict[str, object]) -> str:
    import base64
    import json

    raw = json.dumps(payload, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


@pytest.mark.parametrize(
    "cursor",
    [
        "!!!",
        "eyJiIjoibGl2ZSJ9",
        "a" * 201,
        _cursor({"b": "upcoming", "s": 100_000_000_000_000_000, "i": str(uuid.uuid4())}),  # overflow (L2)
        _cursor({"b": "upcoming", "s": -1, "i": str(uuid.uuid4())}),
        _cursor({"b": "upcoming", "s": True, "i": str(uuid.uuid4())}),
        _cursor({"b": "upcoming", "s": 1, "i": "nope"}),
        _cursor(["upcoming"]),  # type: ignore[arg-type]
    ],
)
async def test_list_bad_cursor_422(api: ApiRig, cursor: str) -> None:
    resp = await _list(api, "upcoming", cursor=cursor)
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")


async def test_cursor_from_another_status_422(api: ApiRig) -> None:
    await _raw_drops(api, 21)
    cursor = (await _list(api, "upcoming")).json()["nextCursor"]
    resp = await _list(api, "results", cursor=cursor)
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")


@pytest.mark.parametrize("status", ["", "LIVE", "draft", "all"])
async def test_list_bad_status_422(api: ApiRig, status: str) -> None:
    assert (await _list(api, status)).status_code == 422
    assert (await api.client.get("/v1/drops")).status_code == 422


@pytest.mark.usefixtures("paid_flags_on")
async def test_detail_fields(api: ApiRig) -> None:
    body = await api.drop_body(entry_fee_santim=1000)
    drop = await api.create_drop(body)
    await api.publish(drop["id"])
    session = await api.consented_session()
    await api.fund(session, 5000)
    await api.client.post(f"/v1/drops/{drop['id']}/registrations", headers=api.write_headers(session))
    resp = await api.client.get(f"/v1/drops/{drop['id']}")
    assert resp.status_code == 200, resp.text
    d = resp.json()
    assert d["status"] == "SCHEDULED"
    assert d["ladderSantim"] == list(DEFAULT_LADDER_SANTIM)
    assert d["phases"] == [{"fromS": p.from_s, "resetS": p.reset_s} for p in DEFAULT_PHASES]
    assert d["maxSpendSantim"] == 1000 + sum(DEFAULT_LADDER_SANTIM) == 16_800  # ETB 168 (TDD §0 #1)
    assert d["registrationClosesAt"] == d["startAt"] == body["startAt"]
    assert d["registrationOpensAt"] == body["registrationOpensAt"]
    assert d["entryFeeSantim"] == 1000 and d["registeredCount"] == 1 and d["bidCount"] == 0
    assert d["maxDurationS"] == 10_800 and d["deadlineAt"] is None and d["winnerHandle"] is None
    product = d["product"]
    assert product["image"] == product["images"][0] == IMAGE
    assert product["condition"] == "NEW" and product["specs"] == {"storage": "128 GB"}
    assert product["deliveryTerms"] == "Free delivery in Addis Ababa"
    assert product["referencePriceSantim"] == 3_960_000
    assert "isRegistered" not in d  # anonymous
    assert "costSantim" not in product and "cost" not in str(product)  # the acquisition cost is ops-only


async def test_draft_and_unknown_404(api: ApiRig) -> None:
    draft = await api.create_drop(await api.drop_body(entry_fee_santim=0))
    for drop_id in (draft["id"], str(uuid.uuid4())):
        for suffix in ("", "/share"):
            resp = await api.client.get(
                f"/v1/drops/{drop_id}{suffix}", headers=api.bearer(await api.consented_session())
            )
            assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND")
    assert (await api.client.get("/v1/drops/nope")).status_code == 422


async def test_drop_whose_product_has_no_image_is_hidden(api: ApiRig) -> None:
    """Only a pre-0003 dev row can be like this (create/publish refuse it); it's hidden, not a 500."""
    async with tx(api.engine) as conn:
        product = await insert_product(conn, images=[])
        drop_id, _ = await insert_drop(conn, product)
    assert (await _list(api, "upcoming")).json()["items"] == []
    assert (await api.client.get(f"/v1/drops/{drop_id}")).status_code == 404


async def test_is_registered_only_with_token(api: ApiRig) -> None:
    joined, other = await api.scheduled_drop(entry_fee_santim=0), await api.scheduled_drop(entry_fee_santim=0)
    session = await api.consented_session()
    await api.client.post(f"/v1/drops/{joined}/registrations", headers=api.write_headers(session))
    anonymous = (await _list(api, "upcoming")).json()["items"]
    assert all("isRegistered" not in d for d in anonymous)
    mine = {
        d["id"]: d["isRegistered"]
        for d in (await _list(api, "upcoming", api.bearer(session))).json()["items"]
    }
    assert mine == {str(joined): True, str(other): False}
    detail = await api.client.get(f"/v1/drops/{joined}", headers=api.bearer(session))
    assert detail.json()["isRegistered"] is True
    before_consent = await api.login("251911000009")  # reads work before consent
    assert (await _list(api, "upcoming", api.bearer(before_consent))).status_code == 200


@pytest.mark.parametrize("header", ["Bearer not-a-token", "Basic dXNlcjpwYXNz", "Bearer", "Bearer ", "token"])
async def test_bad_token_401_on_public_reads(api: ApiRig, header: str) -> None:
    """Plan D9, security review L4: any Authorization header that isn't a valid bearer token is a 401."""
    drop = await api.scheduled_drop(entry_fee_santim=0)
    bad = {"Authorization": header}
    for resp in (await _list(api, "upcoming", bad), await api.client.get(f"/v1/drops/{drop}", headers=bad)):
        assert (resp.status_code, resp.json()["code"]) == (401, "UNAUTHENTICATED"), header
    for path in (f"/v1/drops/{drop}/me", f"/v1/drops/{drop}/share"):
        assert (await api.client.get(path)).status_code == 401


@pytest.mark.usefixtures("paid_flags_on")
async def test_my_drop_state(api: ApiRig) -> None:
    session = await api.consented_session()
    user = await api.fund(session, 5000)
    drop = await api.scheduled_drop(entry_fee_santim=1000)

    async def state() -> dict[str, Any]:
        resp = await api.client.get(f"/v1/drops/{drop}/me", headers=api.bearer(session))
        assert resp.status_code == 200, resp.text
        body: dict[str, Any] = resp.json()
        return body

    assert await state() == {"isRegistered": False, "entryPaidSantim": 0, "bidsUsed": 0, "spentSantim": 0,
                             "nextBidNumber": None, "nextFeeSantim": None, "isLeader": False}  # fmt: skip
    await api.client.post(f"/v1/drops/{drop}/registrations", headers=api.write_headers(session))
    joined = {"isRegistered": True, "entryPaidSantim": 1000, "bidsUsed": 0, "spentSantim": 1000,
              "nextBidNumber": 1, "nextFeeSantim": 200, "isLeader": False}  # fmt: skip
    assert await state() == joined
    async with tx(
        api.engine
    ) as conn:  # what B06 does after 3 bids of 2 + 3 + 5 ETB (no bid rows needed here)
        await conn.execute(
            text(
                "UPDATE registrations SET bids_used = 3, spent_santim = 1000 "
                "WHERE drop_id = :d AND user_id = :u"
            ),
            {"d": drop, "u": user},
        )
        await conn.execute(text("UPDATE drops SET leader_user_id = :u WHERE id = :d"), {"d": drop, "u": user})
    s = await state()
    assert (s["bidsUsed"], s["spentSantim"], s["nextBidNumber"], s["nextFeeSantim"], s["isLeader"]) == (
        3, 2000, 4, 800, True
    )  # fmt: skip
    async with tx(api.engine) as conn:
        await conn.execute(
            text("UPDATE registrations SET bids_used = 10 WHERE drop_id = :d AND user_id = :u"),
            {"d": drop, "u": user},
        )
    s = await state()
    assert (s["nextBidNumber"], s["nextFeeSantim"]) == (None, None)


@pytest.mark.parametrize(
    ("locale", "expected_bits"),
    [
        ("en", ["Join me on DROP", "Galaxy A17", "ETB 10", "(Addis time)"]),
        ("am", ["DROP ላይ ይቀላቀሉኝ", "Galaxy A17", "ETB 10", "መግቢያ"]),
        ("om", ["Join me on DROP", "Galaxy A17"]),  # falls back to English (TDD §9: Afaan Oromo later)
    ],
)
async def test_share_url_and_locale_text(api: ApiRig, locale: str, expected_bits: list[str]) -> None:
    session = await api.consented_session()
    patch = await api.client.patch(
        "/v1/me/preferences", json={"locale": locale}, headers=api.write_headers(session)
    )
    assert patch.status_code == 200
    drop = await api.scheduled_drop(entry_fee_santim=1000)
    resp = await api.client.get(f"/v1/drops/{drop}/share", headers=api.bearer(session))
    assert resp.status_code == 200, resp.text
    assert resp.json()["url"] == f"http://localhost:3000/drop?id={drop}"
    for bit in expected_bits:
        assert bit in resp.json()["text"]


async def test_share_free_entry_says_free(api: ApiRig) -> None:
    session = await api.consented_session()
    drop = await api.scheduled_drop(entry_fee_santim=0)
    text_ = (await api.client.get(f"/v1/drops/{drop}/share", headers=api.bearer(session))).json()["text"]
    assert "Entry free" in text_ or "ነጻ" in text_


async def test_cache_headers(api: ApiRig) -> None:
    """Plan D12: per-user responses are never cached; the anonymous list may be."""
    drop = await api.scheduled_drop(entry_fee_santim=0)
    session = await api.consented_session()
    anonymous = await _list(api, "upcoming")
    assert anonymous.headers.get("cache-control") is None
    assert anonymous.headers["vary"] == "Authorization, Origin"
    anonymous_detail = await api.client.get(f"/v1/drops/{drop}")
    assert (
        anonymous_detail.headers.get("cache-control") is None
        and anonymous_detail.headers["vary"] == "Authorization, Origin"
    )
    assert (await api.client.get("/healthz")).headers.get("cache-control") is None
    for resp in (
        await api.client.get(f"/v1/drops/{uuid.uuid4()}"),  # anonymous 404: still a public read
        await api.client.get("/v1/drops/x/y"),  # not a public read path → no-store (fails closed)
    ):
        assert resp.headers.get("cache-control") == ("no-store" if "/y" in str(resp.url) else None)
    for resp in (
        await api.client.get(f"/v1/drops/{uuid.uuid4()}", headers=api.bearer(session)),
        await api.client.post(f"/v1/drops/{drop}/registrations", headers=api.write_headers(session)),
    ):
        assert resp.headers["cache-control"] == "no-store"
    for resp in (
        await _list(api, "upcoming", api.bearer(session)),
        await api.client.get(f"/v1/drops/{drop}", headers=api.bearer(session)),
        await api.client.get(f"/v1/drops/{drop}/me", headers=api.bearer(session)),
        await api.client.get(f"/v1/drops/{drop}/share", headers=api.bearer(session)),
        await api.client.get("/v1/admin/drops", headers=api.admin_headers("OPS")),
    ):
        assert resp.status_code == 200, resp.text
        assert resp.headers["cache-control"] == "no-store"
