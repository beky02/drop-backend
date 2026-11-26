"""Admin reports (B11, PRD §8 "Reports", TDD §7.3; plan §2.5, D6–D9).

- `drop_report`: one drop's `AdminDropReport`. Counts from the tables; money from the ledger (the drop's own
  fee debits and every reversal pointing at them, whatever their dates: B05 money M2).
- `drops_csv(month)`: one such row per drop that ended in that Addis month.
- `compliance_csv(month)`: the monthly pack (`section,metric,value`), with ledger totals by the entries' own
  dates (criterion 3), so its money and the drop rows' money have different bases by design.

All in the caller's one snapshot; integers only for money and ratios (`core.reports`).
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.hashchain import iso_ms
from app.core.reports import addis_month_bounds, funding_ratio_x10000, month_days, share_bp, top_share_bp
from app.modules.reports import repo
from app.modules.wallet.interface import LedgerType
from app.shared.db import db_now_ms
from app.shared.errors import ErrorCode, ProblemError

COST_COUNTED: Final = frozenset({"AWARDED", "FULFILLED"})  # D7: the product is given away
ENDED_STATUSES: Final = ("AWARDED", "NO_WINNER", "FULFILLED", "FORFEITED", "CANCELLED", "POSTPONED")
CATEGORIES: Final = ("BID", "PAYMENT", "PRIZE", "ACCOUNT", "OTHER")
BREAKS: Final = (("24h", "breaks_started.24h"), ("7d", "breaks_started.7d"), ("30d", "breaks_started.30d"))
FEE_DEBITS: Final = (LedgerType.ENTRY_FEE_DEBIT, LedgerType.BID_DEBIT)
REPORT_COLUMNS: Final = (
    "dropId", "status", "productName", "startAt", "startedAt", "endedAt", "registrations",
    "activeRegistrations", "refundedRegistrations", "activeBidders", "bids", "balanceBids", "tokenBids",
    "entryFeesSantim", "bidFeesSantim", "feesGrossSantim", "entryFeeRefundsSantim", "cancelRefundsSantim",
    "disputeRefundsSantim", "feesRefundedSantim", "feesCollectedSantim", "tokenFaceValueSantim",
    "productCostSantim", "costCountedSantim", "netSantim", "fundingRatio", "winnerHandle", "deliveryStatus",
    "finalHash",
)  # fmt: skip


def _ended_at(row: Any) -> datetime | None:
    if row.status == "CANCELLED":
        found: datetime | None = row.cancelled_at
        return found
    if row.status == "POSTPONED":
        postponed: datetime | None = row.funding_checked_at
        return postponed
    closed: datetime | None = row.closed_at
    return closed


def _ratio_text(x10000: int | None) -> str:
    return "" if x10000 is None else f"{x10000 // 10_000}.{x10000 % 10_000:04d}"


async def _report(conn: AsyncConnection, drop_id: uuid.UUID) -> tuple[dict[str, Any], int | None]:
    """The report and its funding ratio × 10 000 (None when the product cost is 0)."""
    row = await repo.drop(conn, drop_id)
    if row is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404)
    regs, bids, fees = (
        await repo.registrations(conn, drop_id),
        await repo.bids(conn, drop_id),
        await repo.fees(conn, drop_id),
    )
    award = await repo.award(conn, drop_id)
    entry, bid = int(fees.entry_fees), int(fees.bid_fees)
    refunds = (int(fees.entry_refunds), int(fees.cancel_refunds), int(fees.dispute_refunds))
    gross, refunded = entry + bid, sum(refunds)
    collected = gross - refunded
    cost = int(row.cost_santim)
    counted = cost if row.status in COST_COUNTED else 0
    ratio = None if cost == 0 else funding_ratio_x10000(collected, cost)
    if award is None:
        delivery = None
    elif award.claim_status is not None:
        delivery = str(award.claim_status)
    else:
        delivery = "FORFEITED" if award.fulfilment_status == "FORFEITED" else "UNCLAIMED"
    ended = _ended_at(row)
    report = {
        "dropId": str(row.id),
        "status": row.status,
        "productName": row.product_name,
        "startAt": iso_ms(row.start_at),
        "startedAt": None if row.started_at is None else iso_ms(row.started_at),
        "endedAt": None if ended is None else iso_ms(ended),
        "registrations": int(regs.n),
        "activeRegistrations": int(regs.active),
        "refundedRegistrations": int(regs.refunded),
        "activeBidders": int(bids.bidders),
        "bids": int(bids.n),
        "balanceBids": int(bids.balance),
        "tokenBids": 0,  # deprecated, always 0 (B18a: paid bids only)
        "entryFeesSantim": entry,
        "bidFeesSantim": bid,
        "feesGrossSantim": gross,
        "entryFeeRefundsSantim": refunds[0],
        "cancelRefundsSantim": refunds[1],
        "disputeRefundsSantim": refunds[2],
        "feesRefundedSantim": refunded,
        "feesCollectedSantim": collected,
        "tokenFaceValueSantim": 0,  # deprecated, always 0 (B18a)
        "productCostSantim": cost,
        "costCountedSantim": counted,
        "netSantim": collected - counted,
        "fundingRatio": None if ratio is None else ratio / 10_000,
        "winnerHandle": None if award is None else award.handle,
        "deliveryStatus": delivery,
        "finalHash": None if row.head is None else bytes(row.head).hex(),
    }
    return report, ratio


async def drop_report(conn: AsyncConnection, drop_id: uuid.UUID) -> dict[str, Any]:
    return (await _report(conn, drop_id))[0]


def _csv(header: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue()


def _cell(value: object) -> str:
    return "" if value is None else str(value)


FORMULA_START: Final = ("=", "+", "-", "@", "\t", "\r")
TEXT_COLUMNS: Final = frozenset({"productName", "winnerHandle"})


def _text_cell(value: object) -> str:
    """A free-text cell a spreadsheet must not run as a formula (security review S3): `'` in front of one that
    starts like a formula. Numbers aren't text columns, so a negative `netSantim` stays a number."""
    text_ = _cell(value)
    return "'" + text_ if text_.startswith(FORMULA_START) else text_


def _month(month: str) -> tuple[datetime, datetime]:
    try:
        return addis_month_bounds(month)
    except ValueError:
        raise ProblemError(
            ErrorCode.VALIDATION,
            422,
            "month must be YYYY-MM between 2000-01 and 2099-12",
            errors=[{"loc": ["query", "month"], "msg": "must be YYYY-MM", "type": "month"}],
        ) from None


async def _month_reports(
    conn: AsyncConnection, start: datetime, end: datetime
) -> list[tuple[dict[str, Any], int | None]]:
    return [await _report(conn, d) for d in await repo.ended_in(conn, start, end)]


async def drops_csv(conn: AsyncConnection, month: str) -> str:
    """One row per drop that ended in the month, columns in `AdminDropReport`'s required order."""
    start, end = _month(month)
    rows = []
    for report, ratio in await _month_reports(conn, start, end):
        cells = dict(report, fundingRatio=_ratio_text(ratio))
        rows.append([(_text_cell if c in TEXT_COLUMNS else _cell)(cells[c]) for c in REPORT_COLUMNS])
    return _csv(REPORT_COLUMNS, rows)


async def compliance_csv(conn: AsyncConnection, month: str, contract_version: str) -> str:
    """The monthly pack (contract `GET /admin/reports/compliance`): every metric always present."""
    start, end = _month(month)
    now = await db_now_ms(conn)
    c = await repo.counts(conn, start, end)
    by_type = await repo.ledger_by_type(conn, start, end)
    gross = -sum(by_type.get(t.value, (0, 0))[1] for t in FEE_DEBITS)
    refunded = await repo.fee_refunds(conn, start, end)
    spends = await repo.net_spends(conn, start, end)
    breaks = await repo.breaks(conn, start, end)
    cases = await repo.cases(conn, start, end)
    reports = await _month_reports(conn, start, end)
    days = month_days(month)
    roots = await repo.roots(conn, days[0], days[-1] + timedelta(days=1))
    top1, top5 = top_share_bp(spends, 1), top_share_bp(spends, 5)
    fund_fees = sum(r["feesCollectedSantim"] for r, _ in reports)
    fund_cost = sum(r["costCountedSantim"] for r, _ in reports)
    tried = int(c.tried)
    done = await repo.complete(conn, end)

    rows: list[tuple[str, str, object]] = [
        ("meta", "month", month),
        ("meta", "period_start", iso_ms(start)),
        ("meta", "period_end", iso_ms(end)),
        ("meta", "generated_at", iso_ms(now)),
        ("meta", "contract_version", contract_version),
        ("meta", "complete", "true" if done else "false"),
        ("drops", "started", int(c.started)),
        *(("drops", f"ended.{s}", sum(1 for r, _ in reports if r["status"] == s)) for s in ENDED_STATUSES),
        ("people", "new_users", int(c.new_users)),
        ("people", "joined_users", int(c.joined)),
        ("people", "bidders", int(c.bidders)),
        ("people", "spenders", len(spends)),
        ("people", "spenders_net_santim", sum(spends)),
    ]
    for t in LedgerType:
        n, santim = by_type.get(t.value, (0, 0))
        rows += [("ledger", f"{t.value}.count", n), ("ledger", f"{t.value}.santim", santim)]
    rows += [
        ("ledger", "fees.gross_santim", gross),
        ("ledger", "fees.refunded_santim", refunded),
        ("ledger", "fees.net_santim", gross - refunded),
        # deprecated rows, kept and always 0 (B18a D3 = B: paid bids only, no token granted or used)
        ("free_tokens", "granted", 0),
        ("free_tokens", "used", 0),
        ("free_tokens", "expired", 0),
        ("responsible_play", "daily_limit_refused_users", int(c.daily_refused)),
        ("responsible_play", "daily_limit_refused_users_bp", share_bp(int(c.daily_refused), tried)),
        ("responsible_play", "monthly_limit_refused_users", int(c.monthly_refused)),
        ("responsible_play", "monthly_limit_refused_users_bp", share_bp(int(c.monthly_refused), tried)),
        *(("responsible_play", name, breaks.get(duration, 0)) for duration, name in BREAKS),
        ("responsible_play", "self_exclusions_started", breaks.get("6m", 0)),
        ("responsible_play", "top1pct.users", top1[0]),
        ("responsible_play", "top1pct.share_bp", top1[1]),
        ("responsible_play", "top5pct.users", top5[0]),
        ("responsible_play", "top5pct.share_bp", top5[1]),
        ("funding", "fees_santim", fund_fees),
        ("funding", "cost_santim", fund_cost),
        (
            "funding",
            "ratio",
            _ratio_text(None if fund_cost == 0 else funding_ratio_x10000(fund_fees, fund_cost)),
        ),
        ("winners", "awards", int(c.awards)),
        ("winners", "delivered", int(c.delivered)),
        ("winners", "forfeited", int(c.forfeited)),
        *(("support", f"cases.{cat}", cases.get(cat, 0)) for cat in CATEGORIES),
        *(("fairness", f"root.{r.day.isoformat()}", bytes(r.root_hash).hex()) for r in roots),
    ]
    return _csv(("section", "metric", "value"), [(s, m, _cell(v)) for s, m, v in rows])
