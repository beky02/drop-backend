"""B11 criterion 3: report totals equal ledger sums for the period. Every expected number is computed here
with SQL of its own straight from `ledger_entries` (and the other tables), never with the code under test.

Drops really ran (entry fees and bids through the wallet, B07's close and two-admin cancel). A dispute refund
is booked through `wallet.credit` (no route books one yet). Entries on both sides of the month's edges are
inserted with explicit times on a user of their own.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.limits import addis_date
from app.core.money import Santim
from app.core.reports import addis_day_bounds, addis_month_bounds, top_share_bp
from app.modules.public_log.interface import PUBLISH_DELAY, publish_daily_roots
from app.modules.wallet.interface import LedgerType, RefType, credit
from app.shared.db import db_now_ms, tx
from app.shared.ids import uuid7
from tests._api import ApiRig
from tests._db import DbUrls, insert_user
from tests._keys import KeySet
from tests._public_log import cancelled_live_drop, log_rig, no_winner_drop, ran_drop

pytestmark = pytest.mark.slow
FEE = 1000

_DEBITS = (
    "SELECT id, user_id, type, -amount_santim AS santim FROM ledger_entries WHERE "
    "(type = 'ENTRY_FEE_DEBIT' AND ref_id = :d) OR "
    "(type = 'BID_DEBIT' AND ref_id IN (SELECT id FROM bids WHERE drop_id = :d))"
)


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _rows(rig: ApiRig, sql: str, **params: Any) -> list[Any]:
    async with rig.engine.connect() as conn:
        return list((await conn.execute(text(sql), params)).all())


async def _scalar(rig: ApiRig, sql: str, **params: Any) -> int:
    async with rig.engine.connect() as conn:
        return int((await conn.execute(text(sql), params)).scalar_one())


async def _dispute_refund(rig: ApiRig, drop: uuid.UUID) -> int:
    """A dispute refund of the drop's last bid fee paid from the balance (PRD §6: the system was at fault)."""
    (debit,) = await _rows(
        rig,
        "SELECT l.id, l.user_id, -l.amount_santim AS santim FROM ledger_entries l "
        "JOIN bids b ON b.id = l.ref_id "
        "WHERE l.type = 'BID_DEBIT' AND b.drop_id = :d ORDER BY b.seq DESC LIMIT 1",
        d=drop,
    )
    async with tx(rig.engine) as conn:
        await credit(
            conn,
            debit.user_id,
            Santim(int(debit.santim)),
            LedgerType.DISPUTE_REFUND,
            RefType.DISPUTE,
            uuid7(),
            f"dispute:{debit.id}",
            reverses=debit.id,
        )
    return int(debit.santim)


async def _dispute_entry_fee(rig: ApiRig, drop: uuid.UUID) -> int:
    """A dispute refund of one entry fee of the drop (money review M1: untested before)."""
    (debit,) = await _rows(
        rig,
        "SELECT l.id, l.user_id, -l.amount_santim AS santim FROM registrations r "
        "JOIN ledger_entries l ON l.id = r.entry_ledger_entry_id "
        "WHERE r.drop_id = :d ORDER BY r.user_id LIMIT 1",
        d=drop,
    )
    async with tx(rig.engine) as conn:
        await credit(
            conn, debit.user_id, Santim(int(debit.santim)), LedgerType.DISPUTE_REFUND, RefType.DISPUTE,
            uuid7(), f"dispute:{debit.id}", reverses=debit.id,
        )  # fmt: skip
    return int(debit.santim)


def _ratio(fees: int, cost: int) -> float:
    """The contract's rounding (half up, 4 places) from integers, written out here (money review I9)."""
    return ((2 * fees * 10_000 + cost) // (2 * cost)) / 10_000


async def _report(rig: ApiRig, drop: uuid.UUID, role: str = "FINANCE") -> dict[str, Any]:
    resp = await rig.client.get(f"/v1/admin/reports/drops/{drop}", headers=rig.admin_headers(role))
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def _ledger_view(rig: ApiRig, drop: uuid.UUID) -> dict[str, int]:
    debits = await _rows(rig, _DEBITS, d=drop)
    ids = [d.id for d in debits]
    refunds = await _rows(
        rig, "SELECT type, amount_santim FROM ledger_entries WHERE reverses_entry_id = ANY(:ids)", ids=ids
    )

    def refunded(kind: str) -> int:
        return sum(int(r.amount_santim) for r in refunds if r.type == kind)

    return {
        "entryFeesSantim": sum(int(d.santim) for d in debits if d.type == "ENTRY_FEE_DEBIT"),
        "bidFeesSantim": sum(int(d.santim) for d in debits if d.type == "BID_DEBIT"),
        "entryFeeRefundsSantim": refunded("ENTRY_FEE_REFUND"),
        "cancelRefundsSantim": refunded("DROP_CANCEL_REFUND"),
        "disputeRefundsSantim": refunded("DISPUTE_REFUND"),
    }


# ------------------------------------------------------------------ per drop
async def test_drop_report_equals_ledger(rig: ApiRig) -> None:
    ran = await ran_drop(rig, bidders=4, bids=10, entry_fee_santim=FEE)
    other = await cancelled_live_drop(
        rig, bids=5, entry_fee_santim=FEE
    )  # fees and refunds of its own, same DB
    disputed = await _dispute_refund(rig, ran.drop_id) + await _dispute_entry_fee(rig, ran.drop_id)
    report = await _report(rig, ran.drop_id)
    # (1) by the ledger's own references (the code reaches the debits through the bid and registration links)
    ledger = await _ledger_view(rig, ran.drop_id)
    for key, value in ledger.items():
        assert report[key] == value, key
    # (2) by the scenario: 4 entry fees, the balance bids' fees, the two dispute refunds
    balance_fees = await _scalar(
        rig,
        "SELECT coalesce(sum(fee_santim), 0) FROM bids WHERE drop_id = :d AND paid_with = 'BALANCE'",
        d=ran.drop_id,
    )
    assert (report["entryFeesSantim"], report["bidFeesSantim"]) == (4 * FEE, balance_fees)
    assert (report["entryFeeRefundsSantim"], report["cancelRefundsSantim"]) == (0, 0)
    assert report["disputeRefundsSantim"] == disputed > FEE
    assert report["feesGrossSantim"] == 4 * FEE + balance_fees
    assert report["feesCollectedSantim"] == 4 * FEE + balance_fees - disputed
    # (3) the other drop's money stays the other drop's
    theirs = await _report(rig, other.drop_id)
    their_bids = await _scalar(
        rig, "SELECT coalesce(sum(fee_santim), 0) FROM bids WHERE drop_id = :d AND paid_with = 'BALANCE'",
        d=other.drop_id,
    )  # fmt: skip
    assert (theirs["entryFeesSantim"], theirs["bidFeesSantim"]) == (3 * FEE, their_bids)
    assert (theirs["entryFeeRefundsSantim"], theirs["cancelRefundsSantim"]) == (3 * FEE, their_bids)
    assert (theirs["disputeRefundsSantim"], theirs["feesCollectedSantim"]) == (0, 0)

    cost = await _scalar(
        rig,
        "SELECT p.cost_santim FROM drops d JOIN products p ON p.id = d.product_id WHERE d.id = :d",
        d=ran.drop_id,
    )
    assert (report["productCostSantim"], report["costCountedSantim"]) == (cost, cost)  # AWARDED
    assert report["netSantim"] == report["feesCollectedSantim"] - cost
    assert report["fundingRatio"] == _ratio(report["feesCollectedSantim"], cost)
    (counts,) = await _rows(
        rig,
        "SELECT count(*) AS n, count(DISTINCT user_id) AS u, "
        "count(*) FILTER (WHERE paid_with = 'FREE_TOKEN') AS tok, "
        "coalesce(sum(fee_santim) FILTER (WHERE paid_with = 'FREE_TOKEN'), 0) AS tv "
        "FROM bids WHERE drop_id = :d",
        d=ran.drop_id,
    )
    assert (report["bids"], report["activeBidders"], report["tokenBids"]) == (counts.n, counts.u, counts.tok)
    assert report["balanceBids"] == counts.n - counts.tok and report["tokenFaceValueSantim"] == counts.tv
    assert (report["registrations"], report["activeRegistrations"], report["refundedRegistrations"]) == (
        4,
        4,
        0,
    )
    winner = ran.bidders[(10 - 1) % 4]
    assert report["winnerHandle"] == winner.handle and report["deliveryStatus"] == "UNCLAIMED"
    head = await _scalar(
        rig,
        "SELECT count(*) FROM drops WHERE id = :d AND encode(last_bid_hash, 'hex') = :h",
        d=ran.drop_id,
        h=report["finalHash"],
    )
    assert head == 1 and report["status"] == "AWARDED" and report["endedAt"] is not None


async def test_cancelled_drop_report_nets_to_zero(rig: ApiRig) -> None:
    ran = await cancelled_live_drop(rig, bids=6, entry_fee_santim=FEE)
    report = await _report(rig, ran.drop_id, "COMPLIANCE")
    ledger = await _ledger_view(rig, ran.drop_id)
    assert {k: report[k] for k in ledger} == ledger
    assert (
        report["feesGrossSantim"] == report["feesRefundedSantim"] > 0 and report["feesCollectedSantim"] == 0
    )
    assert (report["costCountedSantim"], report["netSantim"], report["fundingRatio"]) == (0, 0, 0.0)
    assert (report["refundedRegistrations"], report["activeRegistrations"]) == (3, 0)
    assert (report["winnerHandle"], report["deliveryStatus"], report["status"]) == (None, None, "CANCELLED")
    assert report["endedAt"] is not None


# ------------------------------------------------------------------ the month
def _parse(body: str) -> dict[str, str]:
    rows = list(csv.reader(io.StringIO(body, newline="")))
    assert rows[0] == ["section", "metric", "value"]
    out = {f"{s}.{m}": v for s, m, v in rows[1:]}
    assert len(out) == len(rows) - 1  # no metric twice
    return out


async def _edge_entries(clean_db: DbUrls, start: datetime, end: datetime) -> None:
    """A user whose TEST_CREDITs sit 1 ms before the month, at its start, at its last ms and at its end."""
    migrator = create_async_engine(
        clean_db.migrator
    )  # as the plan says (the app role could, too: L4 follow-up)
    async with migrator.begin() as conn:
        user = await insert_user(conn)
        balance = 0
        for version, at in enumerate(
            (start - timedelta(milliseconds=1), start, end - timedelta(milliseconds=1), end), 1
        ):
            await conn.execute(
                text(
                    "INSERT INTO ledger_entries (id, user_id, type, amount_santim, balance_before_santim, "
                    "balance_after_santim, ref_type, ref_id, idempotency_key, wallet_version, created_at) "
                    "VALUES (:id, :u, 'TEST_CREDIT', 100, :b, :a, 'TEST', :ref, :k, :v, :at)"
                ),
                {"id": uuid7(), "u": user, "b": balance, "a": balance + 100, "ref": uuid7(),
                 "k": f"edge:{version}", "v": version, "at": at},
            )  # fmt: skip
            balance += 100
    await migrator.dispose()


async def test_compliance_totals_equal_ledger_sums_for_the_month(
    rig: ApiRig, clean_db: DbUrls, contract: dict[str, Any]
) -> None:
    async with rig.engine.connect() as conn:
        now = await db_now_ms(conn)
    eat = timezone(
        timedelta(hours=3)
    )  # the period written out here, not with the code under test (review L6)
    local = now.astimezone(eat)
    start = datetime(local.year, local.month, 1, tzinfo=eat)
    end = datetime(local.year + (local.month == 12), local.month % 12 + 1, 1, tzinfo=eat)
    month, prev_month, next_month = (
        local.strftime("%Y-%m"),
        (start - timedelta(days=1)).strftime("%Y-%m"),
        end.strftime("%Y-%m"),
    )
    assert addis_month_bounds(month) == (start, end)
    awarded = await ran_drop(rig, bidders=3, bids=7, entry_fee_santim=FEE)
    await _dispute_refund(rig, awarded.drop_id)
    await cancelled_live_drop(rig, bids=4, entry_fee_santim=FEE)
    await no_winner_drop(rig)
    await _edge_entries(clean_db, start, end)
    today = addis_date(now)
    await publish_daily_roots(
        rig.engine, now=addis_day_bounds(today)[1] + PUBLISH_DELAY + timedelta(seconds=1)
    )
    case = await rig.client.post(
        "/v1/support/cases",
        json={"category": "BID", "message": "charged twice"},
        headers=awarded.bidders[0].headers(),
    )
    assert case.status_code == 201

    resp = await rig.client.get(
        "/v1/admin/reports/compliance", params={"month": month}, headers=rig.admin_headers("COMPLIANCE")
    )
    assert resp.status_code == 200 and resp.headers["content-type"] == "text/csv; charset=utf-8"
    got = _parse(resp.text)

    # the criterion: every ledger type, count and sum, for [start, end) by the entries' own times
    by_type = {
        r.type: (int(r.n), int(r.s))
        for r in await _rows(
            rig,
            "SELECT type, count(*) AS n, coalesce(sum(amount_santim), 0) AS s FROM ledger_entries "
            "WHERE created_at >= :s AND created_at < :e GROUP BY type",
            s=start, e=end,
        )
    }  # fmt: skip
    for t in LedgerType:
        n, santim = by_type.get(t.value, (0, 0))
        assert (got[f"ledger.{t.value}.count"], got[f"ledger.{t.value}.santim"]) == (str(n), str(santim)), t
    assert set(by_type) <= {t.value for t in LedgerType}
    assert by_type["TEST_CREDIT"][0] >= 2  # the two edge entries inside the month, not the two outside
    gross = -(by_type.get("ENTRY_FEE_DEBIT", (0, 0))[1] + by_type.get("BID_DEBIT", (0, 0))[1])
    refunded = await _scalar(
        rig,
        "SELECT coalesce(sum(r.amount_santim), 0) FROM ledger_entries r JOIN ledger_entries d "
        "ON d.id = r.reverses_entry_id WHERE d.type IN ('ENTRY_FEE_DEBIT', 'BID_DEBIT') "
        "AND r.created_at >= :s AND r.created_at < :e",
        s=start, e=end,
    )  # fmt: skip
    assert (got["ledger.fees.gross_santim"], got["ledger.fees.refunded_santim"]) == (
        str(gross),
        str(refunded),
    )
    assert got["ledger.fees.net_santim"] == str(gross - refunded) and refunded > 0

    spends = [
        int(r.net)
        for r in await _rows(
            rig,
            "SELECT user_id, sum(x) AS net FROM ("
            " SELECT user_id, -amount_santim AS x FROM ledger_entries "
            "  WHERE type IN ('ENTRY_FEE_DEBIT', 'BID_DEBIT') "
            "  AND created_at >= :s AND created_at < :e "
            " UNION ALL SELECT r.user_id, -r.amount_santim FROM ledger_entries r JOIN ledger_entries d "
            "  ON d.id = r.reverses_entry_id WHERE d.type IN ('ENTRY_FEE_DEBIT', 'BID_DEBIT') "
            "  AND r.created_at >= :s AND r.created_at < :e"
            ") t GROUP BY user_id HAVING sum(x) > 0",
            s=start, e=end,
        )
    ]  # fmt: skip
    assert got["people.spenders"] == str(len(spends))
    for pct in (1, 5):
        k, share = top_share_bp(spends, pct)
        assert (
            got[f"responsible_play.top{pct}pct.users"],
            got[f"responsible_play.top{pct}pct.share_bp"],
        ) == (
            str(k),
            str(share),
        )
    bidders = await _scalar(
        rig,
        "SELECT count(DISTINCT user_id) FROM bids WHERE accepted_at >= :s AND accepted_at < :e",
        s=start,
        e=end,
    )
    assert got["people.bidders"] == str(bidders)
    ended = await _rows(rig, "SELECT status FROM drops WHERE status <> 'LIVE'")
    if addis_date(now) == addis_date(await _now(rig)):  # nothing crossed midnight while the test ran
        assert got["drops.ended.AWARDED"] == str(sum(r.status == "AWARDED" for r in ended)) == "1"
        assert got["drops.ended.CANCELLED"] == "1" and got["drops.ended.NO_WINNER"] == "1"
        assert got["support.cases.BID"] == "1" and got["support.cases.OTHER"] == "0"
        assert got[f"fairness.root.{today.isoformat()}"] == await _root(rig, today)
        view = await _ledger_view(rig, awarded.drop_id)
        fees = sum(view[k] for k in ("entryFeesSantim", "bidFeesSantim")) - sum(
            view[k] for k in ("entryFeeRefundsSantim", "cancelRefundsSantim", "disputeRefundsSantim")
        )
        cost = await _scalar(
            rig, "SELECT p.cost_santim FROM drops d JOIN products p ON p.id = d.product_id WHERE d.id = :d",
            d=awarded.drop_id,
        )  # fmt: skip
        assert (got["funding.fees_santim"], got["funding.cost_santim"]) == (
            str(fees),
            str(cost),
        )  # others net 0
        assert got["funding.ratio"] == f"{_ratio(fees, cost):.4f}"
    assert (got["meta.month"], got["meta.contract_version"], got["meta.complete"]) == (
        month,
        str(contract["info"]["version"]),  # B09l: the contract's, never pinned here
        "false",
    )
    assert got["people.spenders_net_santim"] == str(sum(spends))
    # the edge user's four credits: 1 ms before the month, at its start, at its last ms, at its end
    for other, expected in ((prev_month, "1"), (next_month, "1")):
        pack = await rig.client.get(
            "/v1/admin/reports/compliance", params={"month": other}, headers=rig.admin_headers("FINANCE")
        )
        theirs = _parse(pack.text)
        assert (theirs["ledger.TEST_CREDIT.count"], theirs["ledger.TEST_CREDIT.santim"]) == (
            expected,
            "100",
        ), other
    assert got["meta.period_start"].endswith("T21:00:00.000Z")


async def _now(rig: ApiRig) -> datetime:
    async with rig.engine.connect() as conn:
        return await db_now_ms(conn)


async def _root(rig: ApiRig, day: Any) -> str:
    rows = await _rows(rig, "SELECT encode(root_hash, 'hex') AS h FROM daily_roots WHERE day = :d", d=day)
    return str(rows[0].h)


async def test_drops_csv_rows_equal_drop_reports(rig: ApiRig) -> None:
    month = addis_date(await _now(rig)).strftime("%Y-%m")
    drops = [
        (await ran_drop(rig, bidders=2, bids=3, entry_fee_santim=FEE)).drop_id,
        await no_winner_drop(rig),
        (await cancelled_live_drop(rig, bids=2)).drop_id,
    ]
    async with tx(rig.engine) as conn:  # a product name a spreadsheet would run as a formula (review S3)
        await conn.execute(
            text("UPDATE products SET name = '=HYPERLINK(\"https://x/\",\"TV\")' WHERE id = "
                 "(SELECT product_id FROM drops WHERE id = :d)"),
            {"d": drops[1]},
        )  # fmt: skip
    resp = await rig.client.get(
        "/v1/admin/reports/drops", params={"month": month}, headers=rig.admin_headers("OPS")
    )
    assert resp.status_code == 200
    rows = list(csv.DictReader(io.StringIO(resp.text, newline="")))
    assert sorted(r["dropId"] for r in rows) == sorted(str(d) for d in drops)
    for row in rows:
        report = await _report(rig, uuid.UUID(row["dropId"]))
        assert list(row) == list(report)  # the columns, in the report's order
        for key, value in report.items():
            if key == "fundingRatio":
                assert (row[key] == "") == (value is None) and (value is None or float(row[key]) == value)
            elif isinstance(value, str) and value.startswith("="):
                assert row[key] == "'" + value, key  # shown as text in a spreadsheet, never run
            else:
                assert row[key] == ("" if value is None else str(value)), key


# ------------------------------------------------------------------ access and input
@pytest.mark.parametrize(
    ("path", "role", "status"),
    [
        ("drops/{d}", "ADMIN", 200), ("drops/{d}", "OPS", 200), ("drops/{d}", "FINANCE", 200),
        ("drops/{d}", "COMPLIANCE", 200), ("drops/{d}", "SUPPORT", 403),
        ("drops?month=2026-11", "OPS", 200), ("drops?month=2026-11", "SUPPORT", 403),
        ("compliance?month=2026-11", "ADMIN", 200), ("compliance?month=2026-11", "FINANCE", 200),
        ("compliance?month=2026-11", "COMPLIANCE", 200), ("compliance?month=2026-11", "OPS", 403),
        ("compliance?month=2026-11", "SUPPORT", 403),
    ],
)  # fmt: skip
async def test_report_roles(rig: ApiRig, path: str, role: str, status: int) -> None:
    drop = await no_winner_drop(rig)
    url = "/v1/admin/reports/" + path.format(d=drop)
    assert (await rig.client.get(url, headers=rig.admin_headers(role))).status_code == status
    assert (await rig.client.get(url)).status_code == 401
    user = (await ran_drop(rig, bidders=1, bids=1, finish=False, prefix="Usr")).bidders[0]
    assert (await rig.client.get(url, headers={"Authorization": f"Bearer {user.token}"})).status_code == 401


@pytest.mark.parametrize("month", ["2026-13", "2026-1", "1999-12", "2100-01", "26-11", "2026-11-01", ""])
async def test_bad_month_422(rig: ApiRig, month: str) -> None:
    for path in ("drops", "compliance"):
        resp = await rig.client.get(
            f"/v1/admin/reports/{path}", params={"month": month}, headers=rig.admin_headers("ADMIN")
        )
        assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), (path, month)
    missing = await rig.client.get("/v1/admin/reports/compliance", headers=rig.admin_headers("ADMIN"))
    assert missing.status_code == 422


async def test_unknown_drop_404(rig: ApiRig) -> None:
    resp = await rig.client.get(f"/v1/admin/reports/drops/{uuid.uuid4()}", headers=rig.admin_headers("ADMIN"))
    assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND")


async def test_an_empty_month_has_every_metric(rig: ApiRig) -> None:
    resp = await rig.client.get(
        "/v1/admin/reports/compliance", params={"month": "2031-02"}, headers=rig.admin_headers("ADMIN")
    )
    got = _parse(resp.text)
    for t in LedgerType:
        assert got[f"ledger.{t.value}.count"] == "0"
    assert got["funding.ratio"] == "" and got["responsible_play.top5pct.share_bp"] == "0"
    assert not [k for k in got if k.startswith("fairness.")]
    drops = await rig.client.get(
        "/v1/admin/reports/drops", params={"month": "2031-02"}, headers=rig.admin_headers("ADMIN")
    )
    assert drops.text.count("\r\n") == 1  # the header alone
