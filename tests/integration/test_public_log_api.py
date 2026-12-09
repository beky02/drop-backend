"""B11 criterion 1 and the public log: `GET /drops/{dropId}/bids`, `GET /public/drops/{dropId}/log.csv`, and
the standalone verifier on real drops (bids through the API, closed by B07's closer, cancelled by two admins).
B21b (ADR-019 §4): while a drop is LIVE or PAUSED its bid log is its players' (401 / 403), and `log.csv` is
409 until it ends; a live drop's log is read here with a player's token.

The verifier runs as a subprocess with `python -I` from a directory that holds only the CSV: it can't import
the app, so it really is standalone.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from app.core.hashchain import iso_ms
from app.shared.db import tx
from tests._api import ApiRig
from tests._bidders import Bidder, live_drop, make_bidders, post_bid
from tests._db import DbUrls
from tests._drops import insert_drop, insert_product
from tests._keys import KeySet
from tests._public_log import (
    cancelled_live_drop,
    head_hash,
    log_rig,
    no_winner_drop,
    ran_drop,
    rehash_from,
    terms_args,
    verify_log,
)

pytestmark = pytest.mark.slow
COLUMNS = ["seq", "handle", "bid_number", "accepted_at", "prev_hash", "hash"]


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


def _as(bidder: Bidder) -> dict[str, str]:
    return {"Authorization": f"Bearer {bidder.token}"}


async def _csv(rig: ApiRig, drop: uuid.UUID) -> str:
    resp = await rig.client.get(f"/v1/public/drops/{drop}/log.csv")
    assert resp.status_code == 200, resp.text
    return resp.text


def _rows(csv_text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(csv_text, newline="")))


def _text(rows: list[list[str]]) -> str:
    out = io.StringIO()
    csv.writer(out, lineterminator="\r\n").writerows(rows)
    return out.getvalue()


# ------------------------------------------------------------------ criterion 1
async def test_verifier_passes_on_real_closed_drop(rig: ApiRig, tmp_path: Path) -> None:
    ran = await ran_drop(rig, bidders=3, bids=9)
    result = (await rig.client.get(f"/v1/drops/{ran.drop_id}/result")).json()
    assert result["status"] == "AWARDED"
    final = result["finalHash"]
    assert final == await head_hash(rig, ran.drop_id)

    args = await terms_args(rig, ran.drop_id)
    proc = verify_log(tmp_path, await _csv(rig, ran.drop_id), [*args, "--final", final])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.strip() == f"OK 9 bids, final {final}"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["log.csv"]  # nothing else was there to import  # noqa: ASYNC240


def _edit_cell(value: str, column: str) -> str:
    """The smallest change that still looks like data: one hex digit, one letter, +1 ms, +1."""
    if column in ("prev_hash", "hash"):
        return "0" * 64 if value == "" else ("1" if value[0] != "1" else "2") + value[1:]
    if column == "seq":
        return str(int(value) + 1)
    if column == "bid_number":
        return "1" if value == "" else str(int(value) % 10 + 1)
    if column == "handle":
        return "X" if value == "" else value[:-1] + ("a" if value[-1] != "a" else "b")
    if value == "":
        return "2026-12-01T17:00:00.000Z"
    return iso_ms(datetime.fromisoformat(value) + timedelta(milliseconds=1))


async def test_verifier_fails_if_any_row_is_edited(rig: ApiRig, tmp_path: Path) -> None:
    ran = await ran_drop(rig, bidders=3, bids=6)
    args = await terms_args(rig, ran.drop_id)
    final = str(await head_hash(rig, ran.drop_id))
    rows = _rows(await _csv(rig, ran.drop_id))
    header, data = rows[0], rows[1:]
    assert header == COLUMNS and len(data) == 7  # the genesis + 6 bids
    drop_id = str(ran.drop_id)

    edits: dict[str, list[list[str]]] = {}
    for r in range(len(data)):
        for c, column in enumerate(COLUMNS):
            changed = [list(x) for x in data]
            changed[r][c] = _edit_cell(changed[r][c], column)
            edits[f"row {r} {column}"] = changed
    for r in range(len(data)):
        edits[f"delete row {r}"] = data[:r] + data[r + 1 :]
        edits[f"duplicate row {r}"] = data[: r + 1] + data[r:]
    for r in range(len(data) - 1):
        edits[f"swap rows {r} and {r + 1}"] = [*data[:r], data[r + 1], data[r], *data[r + 2 :]]
    last = data[-1]
    appended = [*data, [str(int(last[0]) + 1), last[1], "10", last[3], last[5], "0" * 64]]
    edits["a forged bid appended, chained"] = rehash_from(appended, drop_id, len(appended) - 1)
    edits["a time moved, every later hash recomputed"] = rehash_from(
        [
            *data[:3],
            [data[3][0], data[3][1], data[3][2], _edit_cell(data[3][3], "accepted_at"), "", ""],
            *data[4:],
        ],
        drop_id,
        3,
    )
    edits["header only"] = []

    passed: list[str] = []
    for name, body in edits.items():
        proc = verify_log(tmp_path, _text([header, *body]), [*args, "--final", final])
        if proc.returncode != 1 or not proc.stdout.startswith("FAIL row "):
            passed.append(f"{name}: {proc.returncode} {proc.stdout.strip()}")
        # in-place edits fail even without the published final hash
        if name.startswith("row ") and verify_log(tmp_path, _text([header, *body]), args).returncode != 1:
            passed.append(f"{name} (without --final)")
    assert passed == [], passed

    def swap(i: int, value: str) -> list[str]:
        return [*args[:i], value, *args[i + 1 :]]

    wrong_terms = {
        "drop": swap(1, str(uuid.uuid4())),
        "start": swap(3, iso_ms(datetime.fromisoformat(args[3]) + timedelta(milliseconds=1))),
        "ladder": swap(5, args[5].rsplit(",", 1)[0]),
        "phases": swap(7, "[[0,4]]"),
    }
    text_ok = _text(rows)
    for name, terms in wrong_terms.items():
        proc = verify_log(tmp_path, text_ok, terms)
        assert (proc.returncode, proc.stdout[:10]) == (1, "FAIL row 0"), (name, proc.stdout)
    assert (
        verify_log(tmp_path, text_ok, swap(1, drop_id.upper())).returncode == 0
    )  # B02: the id is lowercased


async def test_no_winner_log_is_genesis_only(rig: ApiRig, tmp_path: Path) -> None:
    drop = await no_winner_drop(rig)
    rows = _rows(await _csv(rig, drop))
    genesis = await head_hash(rig, drop)
    assert rows == [COLUMNS, ["0", "", "", "", "", str(genesis)]]
    result = (await rig.client.get(f"/v1/drops/{drop}/result")).json()
    assert result["finalHash"] == genesis
    proc = verify_log(tmp_path, _text(rows), [*await terms_args(rig, drop), "--final", str(genesis)])
    assert proc.returncode == 0 and proc.stdout.strip() == f"OK 0 bids, final {genesis}"


async def test_cancelled_live_drop_log_verifies(rig: ApiRig, tmp_path: Path) -> None:
    ran = await cancelled_live_drop(rig, bids=5)
    final = str(await head_hash(rig, ran.drop_id))
    proc = verify_log(
        tmp_path, await _csv(rig, ran.drop_id), [*await terms_args(rig, ran.drop_id), "--final", final]
    )
    assert proc.returncode == 0, proc.stdout


# ------------------------------------------------------------------ the paged log
async def test_bids_paged_by_after_seq(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=2, bids=7, finish=False)
    url, player = f"/v1/drops/{ran.drop_id}/bids", _as(ran.bidders[0])
    everything = (await rig.client.get(url, headers=player)).json()["items"]
    assert [b["seq"] for b in everything] == list(range(1, 8))
    pages: list[dict[str, object]] = []
    after = 0
    while True:
        page = (await rig.client.get(url, params={"afterSeq": after, "limit": 3}, headers=player)).json()
        pages.extend(page["items"])
        if len(page["items"]) < 3:
            break
        after = int(page["items"][-1]["seq"])
    assert pages == everything
    assert (await rig.client.get(url, params={"afterSeq": 7}, headers=player)).json() == {"items": []}
    first = everything[0]
    assert set(first) == {
        *("seq", "handle", "bidNumber", "acceptedAt", "prevHash", "hash", "phoneMask"),
        *("resetS", "clockLeftMs"),  # B38 (0.13.47): each bid's clock, not hashed, not in log.csv
    }
    for prev, cur in pairwise(everything):
        assert cur["prevHash"] == prev["hash"]
    async with rig.engine.connect() as conn:
        genesis = (
            await conn.execute(text("SELECT genesis_hash FROM drops WHERE id = :d"), {"d": ran.drop_id})
        ).scalar_one()
    assert first["prevHash"] == bytes(genesis).hex()


async def test_csv_equals_paged_json(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=3, bids=5)  # ended: both are public
    items = (await rig.client.get(f"/v1/drops/{ran.drop_id}/bids")).json()["items"]
    rows = _rows(await _csv(rig, ran.drop_id))[2:]
    assert rows == [
        [str(b["seq"]), b["handle"], str(b["bidNumber"]), b["acceptedAt"], b["prevHash"], b["hash"]]
        for b in items
    ]


async def test_phone_mask_only_if_opted_in(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, deadline_in=timedelta(minutes=5))
    (hidden,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1, prefix="Hid")
    (shown,) = await make_bidders(
        rig.engine, rig.jwt_keys, rig.settings, drop, 1, prefix="Shw", show_masked_phone=True
    )
    for i, who in enumerate((hidden, shown)):
        assert (await post_bid(rig.client, who, drop, 1)).status_code == 201, i
    items = (await rig.client.get(f"/v1/drops/{drop}/bids", headers=_as(hidden))).json()["items"]
    masks = {b["handle"]: b["phoneMask"] for b in items}
    assert masks[hidden.handle] is None
    assert masks[shown.handle] is not None and masks[shown.handle].startswith("+251 9")
    # the current choice: opting out hides it at once
    async with tx(rig.engine) as conn:
        await conn.execute(
            text("UPDATE users SET show_masked_phone = false WHERE id = :u"), {"u": shown.user_id}
        )
    items = (await rig.client.get(f"/v1/drops/{drop}/bids", headers=_as(hidden))).json()["items"]
    assert all(b["phoneMask"] is None for b in items)


async def test_no_full_msisdn_anywhere(rig: ApiRig) -> None:
    live = await ran_drop(rig, bidders=2, bids=3, show_masked_phone=True, finish=False, prefix="Lv")
    ended = await ran_drop(rig, bidders=2, bids=3, show_masked_phone=True, prefix="End")
    async with rig.engine.connect() as conn:
        numbers = [
            str(m)
            for m in (
                await conn.execute(
                    text("SELECT msisdn FROM users WHERE id = ANY(:u)"),
                    {"u": [b.user_id for b in (*live.bidders, *ended.bidders)]},
                )
            ).scalars()
        ]
    bodies = [
        (await rig.client.get(f"/v1/drops/{live.drop_id}/bids", headers=_as(live.bidders[0]))).text,
        (await rig.client.get(f"/v1/drops/{ended.drop_id}/bids")).text,
        await _csv(rig, ended.drop_id),
    ]
    for number in numbers:
        for body in bodies:
            assert number not in body and number[4:] not in body


def _problem(resp: Any, status: int, code: str) -> None:
    assert (resp.status_code, resp.json()["code"]) == (status, code), resp.text
    assert resp.headers["content-type"].startswith("application/problem+json")


async def test_log_csv_409_until_the_drop_ends(rig: ApiRig) -> None:
    """B21b criterion 2: SCHEDULED, LIVE and PAUSED answer 409 `INVALID_STATE` to everyone (a player too, with
    any header); the file once the drop ends; the header alone for a drop cancelled before its start."""
    async with tx(rig.engine) as conn:
        scheduled, _ = await insert_drop(conn, await insert_product(conn))
        cancel_early, _ = await insert_drop(conn, await insert_product(conn))
    (waiting,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, scheduled, 1, prefix="Wt")
    live = await ran_drop(rig, bidders=2, bids=2, finish=False, prefix="Lv")
    paused = await ran_drop(rig, bidders=2, bids=2, finish=False, prefix="Ps")
    assert (await rig.two_admins(paused.drop_id, "pause", reason="a short break"))["status"] == "PAUSED"
    for drop, player in (
        (scheduled, waiting),
        (live.drop_id, live.bidders[0]),
        (paused.drop_id, paused.bidders[0]),
    ):
        for headers in ({}, _as(player), {"Authorization": "Bearer junk"}):
            _problem(
                await rig.client.get(f"/v1/public/drops/{drop}/log.csv", headers=headers),
                409,
                "INVALID_STATE",
            )
    grew = await post_bid(
        rig.client, live.bidders[0], live.drop_id, 2
    )  # still 409: nothing leaks as it grows
    assert grew.status_code == 201, grew.text
    _problem(await rig.client.get(f"/v1/public/drops/{live.drop_id}/log.csv"), 409, "INVALID_STATE")
    ended = await ran_drop(rig, bidders=2, bids=2, prefix="End")
    assert len(_rows(await _csv(rig, ended.drop_id))) == 4  # header, genesis, 2 bids
    assert (await rig.two_admins(cancel_early, "cancel", reason="the supplier pulled out"))[
        "status"
    ] == "CANCELLED"
    assert await _csv(rig, cancel_early) == ",".join(COLUMNS) + "\r\n"  # ended without starting


async def test_bid_log_access_matrix(rig: ApiRig) -> None:
    """B21b criterion 1: no session / signed in but not registered / registered × SCHEDULED, LIVE, PAUSED,
    ended. While LIVE or PAUSED: 401 `UNAUTHENTICATED`, 403 `NOT_REGISTERED`, 200; otherwise 200 for all."""
    async with tx(rig.engine) as conn:
        scheduled, _ = await insert_drop(conn, await insert_product(conn))
    (waiting,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, scheduled, 1, prefix="Wt")
    live = await ran_drop(rig, bidders=2, bids=2, finish=False, prefix="Lv")
    paused = await ran_drop(rig, bidders=2, bids=3, finish=False, prefix="Ps")
    assert (await rig.two_admins(paused.drop_id, "pause", reason="a short break"))["status"] == "PAUSED"
    ended = await ran_drop(rig, bidders=2, bids=2, prefix="End")
    (outsider,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1, prefix="Out")
    # security review MINOR 1: a player who joined and hasn't bid (a late joiner catching up) reads it too
    for ran in (live, paused):
        (joiner,) = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, ran.drop_id, 1, prefix="Jn")
        page = await rig.client.get(f"/v1/drops/{ran.drop_id}/bids", headers=_as(joiner))
        assert page.status_code == 200 and len(page.json()["items"]) == ran.bids, page.text
    drops = {
        "SCHEDULED": (scheduled, waiting, 0),
        "LIVE": (live.drop_id, live.bidders[1], 2),
        "PAUSED": (paused.drop_id, paused.bidders[0], 3),
        "AWARDED": (ended.drop_id, ended.bidders[0], 2),
    }
    for status, (drop, player, bids) in drops.items():
        url = f"/v1/drops/{drop}/bids"
        mine = await rig.client.get(url, headers=_as(player))
        assert mine.status_code == 200 and len(mine.json()["items"]) == bids, (status, mine.text)
        anonymous = await rig.client.get(url)
        stranger = await rig.client.get(url, headers=_as(outsider))
        newest = await rig.client.get(url, params={"order": "desc", "limit": 1}, headers=_as(outsider))
        if status in ("LIVE", "PAUSED"):
            _problem(anonymous, 401, "UNAUTHENTICATED")
            _problem(stranger, 403, "NOT_REGISTERED")
            _problem(newest, 403, "NOT_REGISTERED")
        else:
            assert anonymous.json() == stranger.json() == mine.json(), status
            assert newest.status_code == 200, status
    _problem(await rig.client.get(f"/v1/drops/{uuid.uuid4()}/bids"), 404, "NOT_FOUND")  # 404 before 401


async def test_bid_log_header_ignored_unless_live(rig: ApiRig) -> None:
    """B21b: a header that doesn't verify, a non-bearer one, an ended session and a suspended account all read
    a SCHEDULED or ended drop's log (the header is ignored); while LIVE or PAUSED they are 401, 401, 401 and
    403 `FORBIDDEN` (security review MINOR 2: PAUSED end to end too)."""
    async with tx(rig.engine) as conn:
        scheduled, _ = await insert_drop(conn, await insert_product(conn))
    live = await ran_drop(rig, bidders=3, bids=2, finish=False, prefix="Lv")
    paused = await ran_drop(rig, bidders=2, bids=2, finish=False, prefix="Ps")
    assert (await rig.two_admins(paused.drop_id, "pause", reason="a short break"))["status"] == "PAUSED"
    ended = await ran_drop(rig, bidders=3, bids=2, prefix="End")
    suspended, logged_out = live.bidders[1], live.bidders[2]
    async with tx(rig.engine) as conn:
        await conn.execute(
            text("UPDATE users SET status = 'SUSPENDED' WHERE id = :u"), {"u": suspended.user_id}
        )
        await conn.execute(
            text("UPDATE auth_sessions SET revoked_at = now(), revoke_reason = 'LOGOUT' WHERE user_id = :u"),
            {"u": logged_out.user_id},
        )
    bad = {
        "junk": ({"Authorization": "Bearer junk"}, 401, "UNAUTHENTICATED"),
        "basic": ({"Authorization": "Basic YTpi"}, 401, "UNAUTHENTICATED"),
        "logged out": (_as(logged_out), 401, "UNAUTHENTICATED"),
        "suspended": (_as(suspended), 403, "FORBIDDEN"),
    }
    for name, (headers, status, code) in bad.items():
        for drop in (scheduled, ended.drop_id):
            resp = await rig.client.get(f"/v1/drops/{drop}/bids", headers=headers)
            assert resp.status_code == 200, (name, resp.text)
        for drop in (live.drop_id, paused.drop_id):
            _problem(await rig.client.get(f"/v1/drops/{drop}/bids", headers=headers), status, code)
    assert (
        await rig.client.get(f"/v1/drops/{live.drop_id}/bids", headers=_as(live.bidders[0]))
    ).status_code == 200


async def test_csv_content_type_and_no_store(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=2, bids=2)
    resp = await rig.client.get(
        f"/v1/public/drops/{ran.drop_id}/log.csv", headers={"Authorization": "Bearer junk"}
    )
    assert resp.status_code == 200  # the public log ignores any Authorization header
    assert resp.headers["content-type"] == "text/csv; charset=utf-8"
    assert resp.headers["cache-control"] == "no-store"
    assert resp.content.count(b"\r\n") == 4
    live = await ran_drop(rig, bidders=2, bids=2, finish=False, prefix="Lv")
    mine = await rig.client.get(f"/v1/drops/{live.drop_id}/bids", headers=_as(live.bidders[0]))
    assert mine.headers["cache-control"] == "no-store"  # a player's page while live is never cached


@pytest.mark.parametrize("make", ["unknown", "draft"])
async def test_unknown_or_draft_404(rig: ApiRig, make: str) -> None:
    if make == "unknown":
        drop = uuid.uuid4()
    else:
        async with tx(rig.engine) as conn:
            drop, _ = await insert_drop(conn, await insert_product(conn), status="DRAFT")
    for url in (f"/v1/drops/{drop}/bids", f"/v1/public/drops/{drop}/log.csv", f"/v1/drops/{drop}/result"):
        resp = await rig.client.get(url)
        assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND"), url


Query = Callable[[uuid.UUID], str]


@pytest.mark.parametrize(
    "path",
    [
        "/v1/drops/{d}/bids?afterSeq=-1",
        "/v1/drops/{d}/bids?afterSeq=1.5",
        "/v1/drops/{d}/bids?afterSeq=9223372036854775808",
        "/v1/drops/{d}/bids?limit=0",
        "/v1/drops/{d}/bids?limit=501",
        "/v1/drops/{d}/bids?limit=abc",
        "/v1/drops/not-a-uuid/bids",
        "/v1/public/drops/not-a-uuid/log.csv",
    ],
)
async def test_bad_params_422(rig: ApiRig, path: str) -> None:
    drop = await live_drop(rig.engine)
    resp = await rig.client.get(path.format(d=drop))
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), resp.text


async def test_public_log_reads_are_capped(rig: ApiRig) -> None:
    """Security review S1: at most `public_log_max_in_flight` log reads at once per process; the next one is
    503 at once (holding no connection), so a client looping on a big log can't take the pool from bids."""
    from contextlib import AsyncExitStack

    ran = await ran_drop(rig, bidders=2, bids=2, finish=False)
    app = getattr(rig.client, "_transport").app  # noqa: B009 - the in-process app behind the test client
    cap = app.state.public_log_in_flight
    async with AsyncExitStack() as held:
        for _ in range(rig.settings.public_log_max_in_flight):
            await held.enter_async_context(cap.slot())
        for url in (f"/v1/public/drops/{ran.drop_id}/log.csv", f"/v1/drops/{ran.drop_id}/bids"):
            busy = await rig.client.get(url)
            assert (busy.status_code, busy.json()["code"], busy.headers["retry-after"]) == (
                503,
                "INTERNAL",
                "1",
            )
        assert (await rig.client.get(f"/v1/drops/{ran.drop_id}/result")).status_code == 409  # not capped
    assert (
        await rig.client.get(f"/v1/drops/{ran.drop_id}/bids", headers=_as(ran.bidders[0]))
    ).status_code == 200
    assert (await rig.client.get(f"/v1/public/drops/{ran.drop_id}/log.csv")).status_code == 409  # B21b: live
    assert cap.in_flight == 0
