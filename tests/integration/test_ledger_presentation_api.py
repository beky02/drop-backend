"""B24: `GET /wallet/ledger`'s presentation fields and filters (contract 0.13.12; plan §2, criteria 2–8).

Every entry is booked the way production books it where a route exists (top-ups through the mock telebirr,
bids through the API, the cancel through the two-admin API); demo money, adjustments and dispute refunds
through the wallet's own functions (`pay.fund`, `credit`). The `q` oracle is the unfiltered history filtered
in Python with core's `reference_prefix`, so the SQL filter is held to the shown `reference`.
"""

from __future__ import annotations

import itertools
import re
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.ledger_labels import group_types, reference_prefix
from app.core.money import Santim
from app.modules.wallet.interface import LedgerType, RefType, credit
from app.shared.db import db_now_ms, snapshot, tx
from app.shared.ids import uuid7
from tests._bidders import live_drop, register
from tests._db import approved_adjustment
from tests._payments import PayRig

pytestmark = pytest.mark.slow

REFERENCE = re.compile(r"^(DRP-[0-9A-HJKMNP-TV-Z]{5}-(E|B[0-9]{2})|(TB|DEMO|ADJ)-[0-9A-F]{6})$")
ENTRY = 1000
PRODUCT = "Galaxy A17"  # tests/_drops.insert_product's default
FIELDS = ("type", "group", "reference", "dropId", "dropCode", "productName", "bidNumber")
_RIVALS = itertools.count(900)  # phone numbers of the rivals `_drop` adds


async def _page(pay: PayRig, session: dict[str, Any], **params: str) -> dict[str, Any]:
    resp = await pay.api.client.get("/v1/wallet/ledger", params=params, headers=pay.api.bearer(session))
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def _all(pay: PayRig, session: dict[str, Any], **params: str) -> tuple[list[dict[str, Any]], list[int]]:
    """Every item, page by page with the same filters, and the page sizes."""
    items: list[dict[str, Any]] = []
    sizes: list[int] = []
    cursor: str | None = None
    while True:
        page = await _page(pay, session, **params, **({} if cursor is None else {"cursor": cursor}))
        items += page["items"]
        sizes.append(len(page["items"]))
        cursor = page["nextCursor"]
        if cursor is None:
            return items, sizes


async def _bid(pay: PayRig, session: dict[str, Any], drop: uuid.UUID, number: int) -> None:
    resp = await pay.api.client.post(
        f"/v1/drops/{drop}/bids",
        json={"expectedBidNumber": number, "useFreeToken": False},
        headers=pay.api.write_headers(session),
    )
    assert resp.status_code == 201, resp.text


async def _drop(
    pay: PayRig, players: list[tuple[dict[str, Any], uuid.UUID]], bids: int
) -> tuple[uuid.UUID, str]:
    """A live drop each player joins (entry fee) and bids on `bids` times, in turns; its id and code. A lone
    player gets a rival who bids in between (the leader can't bid again: ALREADY_LEADING)."""
    drop = await live_drop(pay.engine, entry_fee_santim=ENTRY, deadline_in=timedelta(minutes=5))
    turns = list(players)
    if len(players) == 1 and bids > 1:
        rival = await pay.user(next(_RIVALS))
        await pay.fund(rival[1], 20_000)  # nine bids and the entry fee
        turns.append(rival)
    for _session, user in turns:
        async with tx(pay.engine) as conn:
            await register(conn, drop, user, ENTRY, await db_now_ms(conn))
    for number in range(1, bids + 1):
        for session, _user in turns[: len(players)] if number == bids else turns:
            await _bid(pay, session, drop, number)
    code = await pay.one("SELECT code FROM drops WHERE id = :d", d=drop)
    assert code is not None
    return drop, str(code.code)


def _drp(code: str, suffix: str) -> str:
    return f"DRP-{code.removeprefix('DR-')}-{suffix}"


def _tag(ref_id: object) -> str:
    return str(ref_id)[-6:].upper()


def _view(item: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(item[f] for f in FIELDS)


async def _ids(pay: PayRig, sql: str, **params: object) -> set[str]:
    async with snapshot(pay.engine) as conn:
        return {str(r[0]) for r in await conn.execute(text(sql), params)}


async def _ref_of(pay: PayRig, user: uuid.UUID, type_: str) -> uuid.UUID:
    row = await pay.one("SELECT ref_id FROM ledger_entries WHERE user_id = :u AND type = :t", u=user, t=type_)
    assert row is not None
    ref: uuid.UUID = row.ref_id
    return ref


async def _adjust(pay: PayRig, user: uuid.UUID, amount: int) -> uuid.UUID:
    async with tx(pay.engine) as conn:
        approval = await approved_adjustment(conn, user, amount)
        await credit(
            conn,
            user,
            Santim(amount),
            LedgerType.ADMIN_ADJUSTMENT,
            RefType.ADMIN,
            approval,
            f"adj:{approval}",
        )
    return approval


async def _dispute_refund(pay: PayRig, user: uuid.UUID, debit_type: str, ref_id: uuid.UUID) -> None:
    """A DISPUTE_REFUND giving back one debit, through `credit` (no route books one yet)."""
    debit = await pay.one(
        "SELECT id, amount_santim FROM ledger_entries WHERE user_id = :u AND type = :t AND ref_id = :r",
        u=user,
        t=debit_type,
        r=ref_id,
    )
    assert debit is not None
    dispute = uuid7()
    async with tx(pay.engine) as conn:
        await credit(
            conn,
            user,
            Santim(-int(debit.amount_santim)),
            LedgerType.DISPUTE_REFUND,
            RefType.DISPUTE,
            dispute,
            f"dispute:{dispute}",
            reverses=debit.id,
        )


async def _bid_id(pay: PayRig, user: uuid.UUID, drop: uuid.UUID, number: int) -> uuid.UUID:
    row = await pay.one(
        "SELECT id FROM bids WHERE drop_id = :d AND user_id = :u AND bid_number = :n",
        d=drop,
        u=user,
        n=number,
    )
    assert row is not None
    bid: uuid.UUID = row.id
    return bid


# ------------------------------------------------------------------ criterion 2
async def test_fields_for_each_type(pay: PayRig) -> None:
    session, user = await pay.user()
    (order,) = await pay.credited(session, 10_000)
    await pay.fund(user, 500)
    demo = await _ref_of(pay, user, "TEST_CREDIT")
    approval = await _adjust(pay, user, 300)
    drop, code = await _drop(pay, [(session, user)], bids=2)

    items = (await _page(pay, session))["items"]

    d = str(drop)
    assert [_view(i) for i in items] == [
        ("BID_DEBIT", "BID", _drp(code, "B02"), d, code, PRODUCT, 2),
        ("BID_DEBIT", "BID", _drp(code, "B01"), d, code, PRODUCT, 1),
        ("ENTRY_FEE_DEBIT", "ENTRY", _drp(code, "E"), d, code, PRODUCT, None),
        ("ADMIN_ADJUSTMENT", "OTHER", f"ADJ-{_tag(approval)}", None, None, None, None),
        ("TEST_CREDIT", "TOPUP", f"DEMO-{_tag(demo)}", None, None, None, None),
        ("TOPUP_CREDIT", "TOPUP", f"TB-{_tag(order)}", None, None, None, None),
    ]
    assert all(REFERENCE.fullmatch(i["reference"]) for i in items)
    # the label is unchanged (B09): the fallback for a client that reads neither
    assert [i["label"] for i in items[:3]] == [
        f"Bid #2 · {PRODUCT}",
        f"Bid #1 · {PRODUCT}",
        f"Entry fee · {PRODUCT}",
    ]
    assert [i["amountSantim"] for i in items[:3]] == [
        -DEFAULT_LADDER_SANTIM[1],
        -DEFAULT_LADDER_SANTIM[0],
        -ENTRY,
    ]


# ------------------------------------------------------------------ criterion 3
async def test_cancel_refunds_carry_what_they_refund(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 10_000)
    drop, code = await _drop(pay, [(session, user)], bids=2)
    done = await pay.api.two_admins(drop, "cancel", reason="the supplier could not deliver")
    assert done["status"] == "CANCELLED"

    items = (await _page(pay, session))["items"]

    d = str(drop)
    refunds = sorted(_view(i) for i in items if i["group"] == "REFUND")
    assert refunds == sorted(
        [
            ("DROP_CANCEL_REFUND", "REFUND", _drp(code, "B01"), d, code, PRODUCT, 1),
            ("DROP_CANCEL_REFUND", "REFUND", _drp(code, "B02"), d, code, PRODUCT, 2),
            ("ENTRY_FEE_REFUND", "REFUND", _drp(code, "E"), d, code, PRODUCT, None),
        ]
    )
    # each refund quotes what it gives back: a reference finds the debit and its refund, and nothing else
    for suffix, types in (
        ("B01", ["DROP_CANCEL_REFUND", "BID_DEBIT"]),
        ("E", ["ENTRY_FEE_REFUND", "ENTRY_FEE_DEBIT"]),
    ):
        found = (await _page(pay, session, q=_drp(code, suffix)))["items"]
        assert [i["type"] for i in found] == types, suffix
        assert found[0]["amountSantim"] == -found[1]["amountSantim"]


async def test_dispute_refund_follows_its_debit(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 10_000)
    drop, code = await _drop(pay, [(session, user)], bids=1)
    await _dispute_refund(pay, user, "BID_DEBIT", await _bid_id(pay, user, drop, 1))
    await _dispute_refund(pay, user, "ENTRY_FEE_DEBIT", drop)

    items = (await _page(pay, session))["items"]

    d = str(drop)
    assert [_view(i) for i in items[:2]] == [
        ("DISPUTE_REFUND", "REFUND", _drp(code, "E"), d, code, PRODUCT, None),
        ("DISPUTE_REFUND", "REFUND", _drp(code, "B01"), d, code, PRODUCT, 1),
    ]
    assert {i["label"] for i in items[:2]} == {"Refund after your report"}  # its label names no bid (B09)
    assert {i["amountSantim"] for i in items[:2]} == {ENTRY, DEFAULT_LADDER_SANTIM[0]}


# ------------------------------------------------------------------ criteria 4, 5: paging with filters
@pytest.mark.parametrize(
    "params",
    [
        {"group": "TOPUP"},
        {"group": "BID"},
        {"q": "demo-"},
        {"q": "DRP-"},
        {"group": "TOPUP", "q": "D"},
        {"q": "zzz"},
    ],
    ids=lambda p: "&".join(f"{k}={v}" for k, v in p.items()),
)
async def test_filters_page_on_the_cursor(pay: PayRig, params: dict[str, str]) -> None:
    session, user = await pay.user()
    for _ in range(30):
        await pay.fund(user, 100)
    await pay.credited(session, 10_000)
    await _drop(pay, [(session, user)], bids=2)  # in the middle: the cursor crosses lines that don't match
    for _ in range(25):
        await pay.fund(user, 100)
    everything, sizes = await _all(pay, session)
    assert sizes == [50, 9]

    found, sizes = await _all(pay, session, **params)

    types = set(group_types(params["group"])) if "group" in params else None
    prefix = reference_prefix(params["q"]) if "q" in params else None
    expected = [
        i
        for i in everything
        if (types is None or i["type"] in types) and (prefix is None or i["reference"].startswith(prefix))
    ]
    assert found == expected  # the same lines, in the same order: none skipped or repeated
    assert len({i["id"] for i in found}) == len(found)
    assert sizes == ([50, len(expected) - 50] if len(expected) > 50 else [len(expected)])
    if params == {"q": "demo-"}:
        assert len(found) == 55


# ------------------------------------------------------------------ criterion 5: a reference prefix
async def test_q_is_a_reference_prefix(pay: PayRig) -> None:
    session, user = await pay.user()
    (order,) = await pay.credited(session, 10_000)
    await pay.fund(user, 500)
    first, c1 = await _drop(pay, [(session, user)], bids=2)
    _second, c2 = await _drop(pay, [(session, user)], bids=1)
    everything, _ = await _all(pay, session)
    by_q = {
        _drp(c1, "B0").lower(): [_drp(c1, "B02"), _drp(c1, "B01")],  # ignoring case: bids 1–9 of the drop
        _drp(c1, ""): [_drp(c1, "B02"), _drp(c1, "B01"), _drp(c1, "E")],  # `DRP-XXXXX-`
        _drp(c1, "E"): [_drp(c1, "E")],
        _drp(c2, "B01"): [_drp(c2, "B01")],
        f"tb-{_tag(order).lower()}": [f"TB-{_tag(order)}"],
        "TB-": [f"TB-{_tag(order)}"],
        "ADJ": [],
        "zzz": [],
        "-": [],
    }

    for q, references in by_q.items():
        found = (await _page(pay, session, q=q))["items"]
        assert [i["reference"] for i in found] == references, q
    for q in ("D", "DRP-", "drp", "DEMO", f"DRP-{c1[3]}"):  # shorter prefixes: what the oracle says
        found = (await _page(pay, session, q=q))["items"]
        expected = [i for i in everything if i["reference"].startswith(reference_prefix(q))]
        assert found == expected and found, q
    assert all(i["dropId"] == str(first) for i in (await _page(pay, session, q=_drp(c1, "")))["items"])


# ------------------------------------------------------------------ criterion 6 (P2): a typed drop code
async def test_q_reads_a_drop_code(pay: PayRig) -> None:
    session, user = await pay.user()
    await pay.credited(session, 10_000)
    await pay.fund(user, 500)
    drop, code = await _drop(pay, [(session, user)], bids=2)
    await _drop(pay, [(session, user)], bids=1)  # another drop: never found by this one's code
    body = code.removeprefix("DR-")
    mine = [_drp(code, "B02"), _drp(code, "B01"), _drp(code, "E")]

    for typed in (code, code.lower(), body, body.lower(), f"DR{body}"):
        found = (await _page(pay, session, q=typed))["items"]
        assert [i["reference"] for i in found] == mine, typed
        assert {i["dropId"] for i in found} == {str(drop)}
    # nothing else (drop-frontend, 28 Nov 2026): a partial code, or a code with more after it, is a prefix
    for typed in (f"DR-{body[:2]}", f"dr-{body.lower()}-b0", "DR-"):
        assert (await _page(pay, session, q=typed))["items"] == [], typed


async def test_bid_ten_is_b10(pay: PayRig) -> None:
    """The SQL pads to two digits and stops there: bid 10 is `-B10`, and `-B1` finds it, never `-B01`."""
    session, user = await pay.user()
    await pay.credited(session, 20_000)  # the ladder's ten fees and the entry fee
    _drop_id, code = await _drop(pay, [(session, user)], bids=10)
    bids = [i for i in (await _page(pay, session))["items"] if i["type"] == "BID_DEBIT"]
    assert [i["reference"] for i in bids] == [_drp(code, f"B{n:02d}") for n in range(10, 0, -1)]
    assert [i["bidNumber"] for i in bids] == list(range(10, 0, -1))
    found = (await _page(pay, session, q=_drp(code, "B1")))["items"]
    assert [(i["reference"], i["bidNumber"]) for i in found] == [(_drp(code, "B10"), 10)]


# ------------------------------------------------------------------ criterion 7
@pytest.mark.parametrize(
    "params",
    [
        {"group": "bid"},
        {"group": "REFUNDS"},
        {"group": ""},
        {"q": ""},
        {"q": " DRP"},
        {"q": "DRP 7K"},
        {"q": "%"},
        {"q": "_"},
        {"q": "DRP-%"},
        {"q": "é"},
        {"q": "a" * 33},
        {"q": "DRP-\n"},
    ],
)
async def test_bad_filters_422(pay: PayRig, params: dict[str, str]) -> None:
    session, user = await pay.user()
    await pay.fund(user, 500)
    resp = await pay.api.client.get("/v1/wallet/ledger", params=params, headers=pay.api.bearer(session))
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), resp.text
    assert [e["loc"] for e in resp.json()["errors"]] == [["query", next(iter(params))]]


# ------------------------------------------------------------------ criterion 8
async def test_filters_show_only_own_entries(pay: PayRig) -> None:
    alice, a = await pay.user()
    bob, b = await pay.user(1)
    for session in (alice, bob):
        await pay.credited(session, 10_000)
    drop, code = await _drop(pay, [(alice, a), (bob, b)], bids=2)
    own = {
        user: await _ids(pay, "SELECT id FROM ledger_entries WHERE user_id = :u", u=user) for user in (a, b)
    }

    for params in ({}, {"group": "BID"}, {"q": code}, {"q": _drp(code, "B01")}, {"q": "DRP-"}):
        for session, user in ((alice, a), (bob, b)):
            found = (await _page(pay, session, **params))["items"]
            assert found and {i["id"] for i in found} <= own[user], params
            if params:
                assert {i["dropId"] for i in found} == {str(drop)}, params
    # both have a bid #1 in this drop (references aren't unique across users): each sees only their own
    for session, user in ((alice, a), (bob, b)):
        found = (await _page(pay, session, q=_drp(code, "B01")))["items"]
        debit = await _ids(
            pay, "SELECT ledger_entry_id FROM bids WHERE drop_id = :d AND user_id = :u AND bid_number = 1",
            d=drop, u=user,
        )  # fmt: skip
        assert {i["id"] for i in found} == debit
    stranger, _ = await pay.user(2)
    assert (await _page(pay, stranger, q=code))["items"] == []
    assert (await _page(pay, stranger, group="BID"))["items"] == []


# ------------------------------------------------------------------ the guards behind criterion 8 (reviews)
_FORGE = (
    "INSERT INTO ledger_entries (id, user_id, type, amount_santim, balance_before_santim, "
    "balance_after_santim, ref_type, ref_id, idempotency_key, wallet_version, reverses_entry_id) "
    "VALUES (:id, :u, :t, :a, :b, :af, :rt, :rid, :k, :v, :rev)"
)


@pytest.mark.parametrize("forged", ["BID_DEBIT of bob's bid", "DISPUTE_REFUND of bob's entry fee"])
async def test_a_broken_ref_never_shows_another_users_bid(
    pay: PayRig, forged: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the guards off (a superuser, triggers off: what only a broken writer could leave), alice's line
    names bob's bid, or gives back bob's entry fee (which only the join's `r.user_id` stops: a bid is also
    stopped by the bids join's). The page never shows bob's drop or bid: the line has no reference, so the
    page answers 500 and logs the entry's id (no personal data), and `?q=` / `?group=` reads without it."""
    pay.expect_violations = True  # the books are broken on purpose
    alice, a = await pay.user()
    bob, b = await pay.user(1)
    for session in (alice, bob):
        await pay.credited(session, 10_000)
    mine, _ = await _drop(pay, [(alice, a)], bids=1)
    theirs, _ = await _drop(pay, [(bob, b)], bids=1)
    bid = await _bid_id(pay, b, theirs, 1)
    fee = await pay.one(
        "SELECT entry_ledger_entry_id AS id, entry_fee_santim AS santim FROM registrations "
        "WHERE drop_id = :d AND user_id = :u",
        d=theirs,
        u=b,
    )
    last = await pay.one(
        "SELECT balance_after_santim AS b, wallet_version AS v FROM ledger_entries WHERE user_id = :u "
        "ORDER BY wallet_version DESC LIMIT 1",
        u=a,
    )
    assert fee is not None and last is not None
    entry, before = uuid7(), int(last.b)
    if forged.startswith("BID_DEBIT"):  # alice's debit naming bob's bid
        type_, amount, ref_type, ref_id, reverses = "BID_DEBIT", -100, "BID", bid, None
    else:  # alice's refund of bob's entry fee
        type_, amount, ref_type, ref_id = "DISPUTE_REFUND", int(fee.santim), "DISPUTE", uuid7()
        reverses = fee.id
    await pay.as_superuser(
        _FORGE,
        id=entry,
        u=a,
        t=type_,
        a=amount,
        b=before,
        af=before + amount,
        rt=ref_type,
        rid=ref_id,
        k=f"forged:{entry}",
        v=int(last.v) + 1,
        rev=reverses,
    )
    capsys.readouterr()

    whole = await pay.api.client.get("/v1/wallet/ledger", headers=pay.api.bearer(alice))

    assert (whole.status_code, whole.json()["code"]) == (500, "INTERNAL")
    logged = capsys.readouterr().out
    assert "wallet.ledger_line_unreadable" in logged and str(entry) in logged
    assert str(theirs) not in logged and str(bid) not in logged
    for params in ({"q": "DRP-"}, {"q": "D"}, {"group": "TOPUP"}, {"group": "ENTRY"}):
        found = (await _page(pay, alice, **params))["items"]
        assert found and str(entry) not in {i["id"] for i in found}, params
        assert {i["dropId"] for i in found} <= {None, str(mine)}, params
