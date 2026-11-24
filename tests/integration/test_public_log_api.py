"""B11 criterion 1 and the public log: `GET /drops/{dropId}/bids`, `GET /public/drops/{dropId}/log.csv`, and
the standalone verifier on real drops (bids through the API, closed by B07's closer, cancelled by two admins).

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

import pytest
from sqlalchemy import text

from app.core.hashchain import iso_ms
from app.shared.db import tx
from tests._api import ApiRig
from tests._bidders import live_drop, make_bidders, post_bid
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
    assert ran.token_bids > 0  # token bids are in the chain like any other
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
    url = f"/v1/drops/{ran.drop_id}/bids"
    everything = (await rig.client.get(url)).json()["items"]
    assert [b["seq"] for b in everything] == list(range(1, 8))
    pages: list[dict[str, object]] = []
    after = 0
    while True:
        page = (await rig.client.get(url, params={"afterSeq": after, "limit": 3})).json()["items"]
        pages.extend(page)
        if len(page) < 3:
            break
        after = int(page[-1]["seq"])
    assert pages == everything
    assert (await rig.client.get(url, params={"afterSeq": 7})).json() == {"items": []}
    first = everything[0]
    assert set(first) == {"seq", "handle", "bidNumber", "acceptedAt", "prevHash", "hash", "phoneMask"}
    for prev, cur in pairwise(everything):
        assert cur["prevHash"] == prev["hash"]
    async with rig.engine.connect() as conn:
        genesis = (
            await conn.execute(text("SELECT genesis_hash FROM drops WHERE id = :d"), {"d": ran.drop_id})
        ).scalar_one()
    assert first["prevHash"] == bytes(genesis).hex()


async def test_csv_equals_paged_json(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=3, bids=5, finish=False)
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
    items = (await rig.client.get(f"/v1/drops/{drop}/bids")).json()["items"]
    masks = {b["handle"]: b["phoneMask"] for b in items}
    assert masks[hidden.handle] is None
    assert masks[shown.handle] is not None and masks[shown.handle].startswith("+251 9")
    # the current choice: opting out hides it at once
    async with tx(rig.engine) as conn:
        await conn.execute(
            text("UPDATE users SET show_masked_phone = false WHERE id = :u"), {"u": shown.user_id}
        )
    items = (await rig.client.get(f"/v1/drops/{drop}/bids")).json()["items"]
    assert all(b["phoneMask"] is None for b in items)


async def test_no_full_msisdn_anywhere(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=2, bids=3, show_masked_phone=True, finish=False)
    async with rig.engine.connect() as conn:
        numbers = [
            str(m)
            for m in (
                await conn.execute(
                    text("SELECT msisdn FROM users WHERE id = ANY(:u)"),
                    {"u": [b.user_id for b in ran.bidders]},
                )
            ).scalars()
        ]
    bodies = [
        (await rig.client.get(f"/v1/drops/{ran.drop_id}/bids")).text,
        await _csv(rig, ran.drop_id),
    ]
    for number in numbers:
        for body in bodies:
            assert number not in body and number[4:] not in body


async def test_live_drop_log_so_far(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=2, bids=2, finish=False)
    assert len(_rows(await _csv(rig, ran.drop_id))) == 4  # header, genesis, 2 bids
    await post_bid(rig.client, ran.bidders[0], ran.drop_id, 2)
    assert len(_rows(await _csv(rig, ran.drop_id))) == 5


async def test_scheduled_drop_header_only(rig: ApiRig) -> None:
    async with tx(rig.engine) as conn:
        drop, _ = await insert_drop(conn, await insert_product(conn))
    resp = await rig.client.get(f"/v1/public/drops/{drop}/log.csv")
    assert resp.status_code == 200
    assert resp.text == ",".join(COLUMNS) + "\r\n"
    assert (await rig.client.get(f"/v1/drops/{drop}/bids")).json() == {"items": []}


async def test_csv_content_type_and_no_store(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=2, bids=2, finish=False)
    resp = await rig.client.get(
        f"/v1/public/drops/{ran.drop_id}/log.csv", headers={"Authorization": "Bearer junk"}
    )
    assert resp.status_code == 200  # the public log ignores any Authorization header
    assert resp.headers["content-type"] == "text/csv; charset=utf-8"
    assert resp.headers["cache-control"] == "no-store"
    assert resp.content.count(b"\r\n") == 4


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
    assert (await rig.client.get(f"/v1/public/drops/{ran.drop_id}/log.csv")).status_code == 200
    assert cap.in_flight == 0
