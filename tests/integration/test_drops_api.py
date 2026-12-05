"""B05 read API: `GET /drops`, `GET /drops/{id}`, `GET /drops/{id}/me`, `GET /drops/{id}/share`; B19a's
`GET /drops/by-code/{code}`, the code and the catalogue fields (plan criteria 2–6, 9)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.clock import DEFAULT_PHASES
from app.core.drop_codes import PATTERN
from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.schedule import PHASE_KINDS
from app.shared.db import tx
from tests._api import ApiRig
from tests._drops import IMAGE, insert_drop, insert_product, legacy_gate_postpone, move_status

pytestmark = pytest.mark.slow


async def _set_status(
    api: ApiRig, drop_id: uuid.UUID | str, status: str, leader: uuid.UUID | None = None
) -> None:
    """Move a drop where the engine would, through real transitions (B07 status guard): anything past
    SCHEDULED gets a start and a deadline on the way through LIVE. POSTPONED: an old gate postpone (B25d: no
    transition makes one since 0024)."""
    if status == "POSTPONED":
        await legacy_gate_postpone(api.engine, uuid.UUID(str(drop_id)), events=False)
    async with tx(api.engine) as conn:
        if status not in ("SCHEDULED", "POSTPONED"):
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
    assert d["phases"] == [  # B26c: admin create stores the kinds given (the five here)
        {"fromS": p.from_s, "resetS": p.reset_s, "kind": k}
        for p, k in zip(DEFAULT_PHASES, PHASE_KINDS, strict=True)
    ]
    assert d["maxSpendSantim"] == 1000 + sum(DEFAULT_LADDER_SANTIM) == 16_800  # ETB 168 (TDD §0 #1)
    assert d["registrationClosesAt"] == d["startAt"] == body["startAt"]
    assert d["registrationOpensAt"] == body["registrationOpensAt"]
    assert d["entryFeeSantim"] == 1000 and d["registeredCount"] == 1 and d["bidCount"] == 0
    assert d["maxDurationS"] is None and d["deadlineAt"] is None and d["winnerHandle"] is None  # B26c: null
    assert PATTERN.fullmatch(d["code"]) and d["code"] == drop["code"]  # B19a: the DRAFT had it already
    product = d["product"]
    assert product["image"] == product["images"][0] == IMAGE
    assert product["category"] == "PHONE"  # B19a
    assert "imageSmall" not in product and "imageMedium" not in product  # none in the catalogue: `image`
    assert product["condition"] == "NEW" and product["specs"] == {"storage": "128 GB"}
    assert product["deliveryTerms"] == "Free delivery in Addis Ababa"
    assert product["referencePriceSantim"] == 3_960_000
    assert "isRegistered" not in d  # anonymous
    assert "costSantim" not in product and "cost" not in str(product)  # the acquisition cost is ops-only


async def test_max_duration_is_null(api: ApiRig) -> None:
    """B26c (0.13.36): `DropDetail.maxDurationS` is always null, also for a drop stored with another value
    before it (the column stays, unused since B26a)."""
    async with tx(api.engine) as conn:
        drop_id, _ = await insert_drop(conn, await insert_product(conn), max_duration_s=3600)
    resp = await api.client.get(f"/v1/drops/{drop_id}")
    assert resp.status_code == 200 and resp.json()["maxDurationS"] is None


async def _phases_of(api: ApiRig, **drop: Any) -> list[dict[str, Any]]:
    async with tx(api.engine) as conn:
        drop_id, _ = await insert_drop(conn, await insert_product(conn), **drop)
    resp = await api.client.get(f"/v1/drops/{drop_id}")
    assert resp.status_code == 200, resp.text
    phases: list[dict[str, Any]] = resp.json()["phases"]
    return phases


async def test_detail_phase_kinds_stored_win(api: ApiRig) -> None:
    """B26b: a drop stored with its kinds (as `make seed`; admin create from B26c) is sent with them, even
    where the rule would name it otherwise."""
    phases = ((0, 300), (1200, 60), (2700, 10))
    got = await _phases_of(api, phases=phases, kinds=("WARMUP", "HOT", "LAST"))
    assert got == [
        {"fromS": 0, "resetS": 300, "kind": "WARMUP"},
        {"fromS": 1200, "resetS": 60, "kind": "HOT"},
        {"fromS": 2700, "resetS": 10, "kind": "LAST"},
    ]


@pytest.mark.parametrize(
    ("phases", "kinds"),
    [
        (((0, 300), (1200, 180), (2100, 60), (2700, 30)), ["WARMUP", "HEATING", "HOT", "FINAL"]),  # pre-B26a
        (((0, 300), (1200, 180), (2100, 60), (2700, 30), (3600, 10)), list(PHASE_KINDS)),
        (((0, 60),), ["FINAL"]),
        (((0, 120), (600, 30)), ["WARMUP", "FINAL"]),
    ],
)
async def test_detail_phase_kinds_by_the_rule(
    api: ApiRig, phases: tuple[tuple[int, int], ...], kinds: list[str]
) -> None:
    """Plan D1: a drop stored without kinds (made before B26c) is named by its number of phases, anchored at
    the end."""
    got = await _phases_of(api, phases=phases)
    assert [(p["fromS"], p["resetS"]) for p in got] == list(phases)
    assert [p["kind"] for p in got] == kinds


async def test_detail_phase_kinds_null_past_five(api: ApiRig) -> None:
    """Plan D2: no valid naming of 6 phases (admin create took up to 8 before B26c): `kind` sent, null."""
    six = tuple((60 * i, 300 - 30 * i) for i in range(6))
    got = await _phases_of(api, phases=six)
    assert [p["kind"] for p in got] == [None] * 6 and all("kind" in p for p in got)


async def test_draft_and_unknown_404(api: ApiRig) -> None:
    draft = await api.create_drop(await api.drop_body(entry_fee_santim=0))
    for drop_id in (draft["id"], str(uuid.uuid4())):
        for suffix in ("", "/share", "/me"):  # B23b: `/me` too, 404 before any registration or bids read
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
                             "nextBidNumber": None, "nextFeeSantim": None, "isLeader": False,
                             "maxBids": 10, "bids": []}  # fmt: skip
    await api.client.post(f"/v1/drops/{drop}/registrations", headers=api.write_headers(session))
    joined = {"isRegistered": True, "entryPaidSantim": 1000, "bidsUsed": 0, "spentSantim": 1000,
              "nextBidNumber": 1, "nextFeeSantim": 200, "isLeader": False, "maxBids": 10,
              "bids": []}  # fmt: skip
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
    code = (await api.client.get(f"/v1/drops/{drop}")).json()["code"]
    assert resp.json()["url"] == f"https://localhost:3000/d/{code}"  # B23e: the share page (B19a: the code)
    for bit in expected_bits:
        assert bit in resp.json()["text"]


async def test_share_free_entry_says_free(api: ApiRig) -> None:
    session = await api.consented_session()
    drop = await api.scheduled_drop(entry_fee_santim=0)
    text_ = (await api.client.get(f"/v1/drops/{drop}/share", headers=api.bearer(session))).json()["text"]
    assert "Entry free" in text_ or "ነጻ" in text_


SHARED_5S = "public, max-age=0, s-maxage=5"  # B31 (contract 0.13.35): the drop reads' N


async def test_cache_headers(api: ApiRig) -> None:
    """Plan D12: per-user responses are never cached; B31: the anonymous drop reads are shared for 5 s."""
    drop = await api.scheduled_drop(entry_fee_santim=0)
    session = await api.consented_session()
    anonymous = await _list(api, "upcoming")
    assert anonymous.headers["cache-control"] == SHARED_5S
    assert anonymous.headers["vary"] == "Authorization, Origin"
    anonymous_detail = await api.client.get(f"/v1/drops/{drop}")
    assert (
        anonymous_detail.headers["cache-control"] == SHARED_5S
        and anonymous_detail.headers["vary"] == "Authorization, Origin"
    )
    assert (await api.client.get("/healthz")).headers.get("cache-control") is None
    for resp in (
        # B19a: an anonymous public read's error is no-store (a 404 is heuristically cacheable)
        await api.client.get(f"/v1/drops/{uuid.uuid4()}"),
        await api.client.get("/v1/drops/nope"),  # 422
        await _list(api, "nope"),  # 422
        await api.client.get("/v1/drops/by-code/DR-00000"),  # 404
        await api.client.get("/v1/drops/x/y"),  # not a public read path → no-store (fails closed)
    ):
        assert resp.status_code >= 400, resp.url
        assert resp.headers.get("cache-control") == "no-store", resp.url
    code = (await api.client.get(f"/v1/drops/{drop}")).json()["code"]
    by_code = await api.client.get(f"/v1/drops/by-code/{code}")
    assert by_code.status_code == 200 and by_code.headers["cache-control"] == SHARED_5S
    assert by_code.headers["vary"] == "Authorization, Origin"
    with_token = await api.client.get(f"/v1/drops/by-code/{code}", headers=api.bearer(session))
    assert with_token.status_code == 200 and with_token.headers["cache-control"] == "no-store"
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


# ---------------------------------------------------------------- B19a: codes and the catalogue
async def _code_of(api: ApiRig, drop_id: uuid.UUID | str) -> str:
    code: str = (await api.client.get(f"/v1/drops/{drop_id}")).json()["code"]
    return code


async def test_by_code_equals_by_id(api: ApiRig) -> None:
    drop = await api.scheduled_drop(entry_fee_santim=1000)
    by_id = await api.client.get(f"/v1/drops/{drop}")
    by_code = await api.client.get(f"/v1/drops/by-code/{by_id.json()['code']}")
    assert by_code.status_code == 200, by_code.text
    assert by_code.json() == by_id.json()


async def test_by_code_spellings(api: ApiRig) -> None:
    drop = await api.scheduled_drop(entry_fee_santim=0)
    code = await _code_of(api, drop)
    body = code[3:]
    look_alike = body.replace("0", "o").replace("1", "l")
    for spelling in (
        code,
        code.lower(),
        body,
        body.lower(),
        "DR" + body,
        "dr-" + look_alike,
        look_alike.upper(),
    ):
        resp = await api.client.get(f"/v1/drops/by-code/{spelling}")
        assert (resp.status_code, resp.json().get("id")) == (200, str(drop)), spelling


async def test_by_code_with_token_carries_is_registered(api: ApiRig) -> None:
    joined = await api.scheduled_drop(entry_fee_santim=0)
    session = await api.consented_session()
    await api.client.post(f"/v1/drops/{joined}/registrations", headers=api.write_headers(session))
    code = await _code_of(api, joined)
    resp = await api.client.get(f"/v1/drops/by-code/{code}", headers=api.bearer(session))
    assert (
        resp.status_code == 200
        and resp.json()["isRegistered"] is True
        and resp.json()["registeredCount"] == 1
    )
    assert "isRegistered" not in (await api.client.get(f"/v1/drops/by-code/{code}")).json()


async def test_by_code_draft_and_unknown_are_404(api: ApiRig) -> None:
    draft = await api.create_drop(await api.drop_body(entry_fee_santim=0))
    assert PATTERN.fullmatch(draft["code"])  # the DRAFT has its code, but users can't read it
    taken = {draft["code"], await _code_of(api, await api.scheduled_drop(entry_fee_santim=0))}
    unknown = next(c for c in ("DR-00000", "DR-00001") if c not in taken)
    answers = [
        await api.client.get(f"/v1/drops/by-code/{code}") for code in (draft["code"], unknown, "7K2QU")
    ]
    for resp in answers:  # security review N3: a DRAFT's code, an unknown one and a non-code look the same
        assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND")
        assert resp.json() == answers[0].json()
        assert (resp.headers["cache-control"], resp.headers["vary"]) == ("no-store", "Authorization, Origin")


async def test_by_code_hides_a_product_with_no_image(api: ApiRig) -> None:
    async with tx(api.engine) as conn:
        await insert_drop(conn, await insert_product(conn, images=[]), code="DR-N0MG1")
    assert (await api.client.get("/v1/drops/by-code/DR-N0MG1")).status_code == 404


@pytest.mark.parametrize(
    "raw", ["DR-7K2Q", "7K2QU", "DR-7K2Q9X", "x" * 40, "DR_7K2Q9", "7K%202Q", "%E2%80%8B7K2Q9", "DR-7K2Q9%20"]
)
async def test_by_code_non_code_is_404(api: ApiRig, raw: str) -> None:
    """Contract 0.13.7: anything that isn't a code is 404, never 422 (plan §7 conflict 3)."""
    resp = await api.client.get(f"/v1/drops/by-code/{raw}")
    assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND"), raw
    assert raw not in resp.json().get("detail", "")


@pytest.mark.parametrize("header", ["Bearer not-a-token", "Basic dXNlcjpwYXNz"])
async def test_by_code_bad_token_is_401(api: ApiRig, header: str) -> None:
    code = await _code_of(api, await api.scheduled_drop(entry_fee_santim=0))
    resp = await api.client.get(f"/v1/drops/by-code/{code}", headers={"Authorization": header})
    assert (resp.status_code, resp.json()["code"]) == (401, "UNAUTHENTICATED")
    assert resp.headers["cache-control"] == "no-store"


async def test_by_code_route_wins_over_drop_id_routes(api: ApiRig) -> None:
    """Plan criterion 9: `share` is a code (DR-SHARE): `/drops/by-code/…` never reaches `/drops/{dropId}/…`
    (a 422 on `dropId` there)."""
    for word in ("share", "bids", "result", "me", "registrations"):
        resp = await api.client.get(f"/v1/drops/by-code/{word}")
        assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND"), word
    async with tx(api.engine) as conn:
        drop_id, _ = await insert_drop(conn, await insert_product(conn), code="DR-SHARE")
    resp = await api.client.get("/v1/drops/by-code/share")
    assert (resp.status_code, resp.json()["id"], resp.json()["code"]) == (200, str(drop_id), "DR-SHARE")


async def test_list_and_detail_carry_the_code(api: ApiRig) -> None:
    drop = await api.scheduled_drop(entry_fee_santim=0)
    detail = (await api.client.get(f"/v1/drops/{drop}")).json()
    [item] = (await _list(api, "upcoming")).json()["items"]
    assert item["code"] == detail["code"] and PATTERN.fullmatch(item["code"])


async def test_catalogue_fields_in_list_and_detail(api: ApiRig) -> None:
    small, medium = "https://cdn.drop.example/p/tv-160.webp", "https://cdn.drop.example/p/tv-720.webp"
    product = await api.product(name="Smart TV", category="TV", image_small=small, image_medium=medium)
    drop = await api.scheduled_drop(product_id=product, entry_fee_santim=0)
    [item] = (await _list(api, "upcoming")).json()["items"]
    assert item["product"] == {
        "name": "Smart TV",
        "image": IMAGE,
        "imageSmall": small,
        "imageMedium": medium,
        "category": "TV",
        "kind": "PRODUCT",  # B33 (0.13.41): every product made without one
        "items": [],
        "referencePriceSantim": 3_960_000,
    }
    detail = (await api.client.get(f"/v1/drops/{drop}")).json()["product"]
    assert (detail["imageSmall"], detail["imageMedium"], detail["category"]) == (small, medium, "TV")


async def test_image_sizes_omitted_when_absent(api: ApiRig) -> None:
    await api.scheduled_drop(product_id=await api.product(category="APPLIANCE"), entry_fee_santim=0)
    [item] = (await _list(api, "upcoming")).json()["items"]
    assert item["product"]["category"] == "APPLIANCE"
    assert "imageSmall" not in item["product"] and "imageMedium" not in item["product"]


async def test_reference_price_null_on_the_summary(api: ApiRig) -> None:
    async with tx(api.engine) as conn:
        product = await insert_product(conn)
        await conn.execute(
            text("UPDATE products SET reference_price_santim = NULL WHERE id = :p"), {"p": product}
        )
    await api.scheduled_drop(product_id=product, entry_fee_santim=0)
    [item] = (await _list(api, "upcoming")).json()["items"]
    assert "referencePriceSantim" in item["product"] and item["product"]["referencePriceSantim"] is None
