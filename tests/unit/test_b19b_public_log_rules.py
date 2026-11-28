"""B19b, without a database: `bids_page` refuses a mixed page (a caller bug: the router answers 422 first),
the router's mixing rule (plan D2), and `endedAt`'s rule (the daily roots' `_ENDED_IN`). B21b: who reads the
bid log of a running drop (`check_reader`, its refusals before any registration read)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.lifecycle import STATUSES
from app.modules.public_log import router, service
from app.shared.errors import ProblemError

NO_CONN = cast(AsyncConnection, None)  # every refusal comes before the first statement
CLOSED_AT = datetime(2026, 11, 27, 17, 0, 0, 123000, tzinfo=UTC)
CANCELLED_AT = datetime(2026, 11, 27, 18, 0, 0, 456000, tzinfo=UTC)
GENESIS = "ab" * 32


@pytest.mark.parametrize(
    "kwargs",
    [
        {"after_seq": 1, "newest_first": True},  # afterSeq with desc
        {"after_seq": 0, "before_seq": 5},  # beforeSeq without desc
        {"after_seq": 0, "newest_first": True, "before_seq": 0},  # beforeSeq below 1
        {"after_seq": 0, "newest_first": True, "before_seq": 2**63},  # beyond bigint
        {"after_seq": -1},
        {"after_seq": 0, "limit": 0},
        {"after_seq": 0, "limit": 501},
    ],
)
async def test_bids_page_refuses_a_mix(kwargs: dict[str, Any]) -> None:
    args = {"limit": 10, **kwargs}
    after_seq, limit = args.pop("after_seq"), args.pop("limit")
    with pytest.raises(ValueError):
        await service.bids_page(NO_CONN, uuid.uuid4(), after_seq, limit, reader=None, **args)


@pytest.mark.parametrize(
    ("order", "after_seq", "before_seq", "bad"),
    [
        ("desc", 0, None, "afterSeq"),  # even 0 (D2)
        ("desc", 3, 9, "afterSeq"),
        ("asc", None, 4, "beforeSeq"),
        ("asc", 2, 4, "beforeSeq"),
    ],
)
def test_router_mixing_is_422(order: str, after_seq: int | None, before_seq: int | None, bad: str) -> None:
    with pytest.raises(ProblemError) as caught:
        router._newest_first(order, after_seq, before_seq)
    problem = caught.value
    assert problem.status == 422 and problem.code.value == "VALIDATION"
    assert [e["loc"] for e in problem.extra["errors"]] == [["query", bad]]


@pytest.mark.parametrize(
    ("order", "after_seq", "before_seq", "newest"),
    [
        ("asc", None, None, False),
        ("asc", 5, None, False),
        ("desc", None, None, True),
        ("desc", None, 7, True),
    ],
)
def test_router_page_orders(order: str, after_seq: int | None, before_seq: int | None, newest: bool) -> None:
    assert router._newest_first(order, after_seq, before_seq) is newest


def _drop(
    status: str, *, closed_at: datetime | None = None, genesis: str | None = GENESIS
) -> service.PublicDrop:
    return service.PublicDrop(
        id=uuid.uuid4(),
        code="DR-7K2Q9",
        status=status,
        start_at=CLOSED_AT,
        ladder=(),
        phases=(),
        last_seq=0,
        genesis_hash=genesis,
        last_bid_hash=None,
        closed_at=closed_at,
        cancel_reason=None,
    )


@pytest.mark.parametrize("status", ["AWARDED", "NO_WINNER", "FULFILLED", "FORFEITED"])
def test_ended_at_closed_is_closed_at(status: str) -> None:
    assert service.ended_at(_drop(status, closed_at=CLOSED_AT), CANCELLED_AT) == CLOSED_AT


def test_ended_at_cancelled_after_start_is_the_cancel() -> None:
    assert service.ended_at(_drop("CANCELLED"), CANCELLED_AT) == CANCELLED_AT


@pytest.mark.parametrize(
    "drop",
    [
        _drop("CANCELLED", genesis=None),
        _drop("POSTPONED", genesis=None),
        _drop("POSTPONED"),
        _drop("AWARDED", closed_at=CLOSED_AT, genesis=None),  # no chain: not in a daily root (_ENDED_IN)
    ],
    ids=["cancelled-before-start", "postponed", "postponed-with-genesis", "closed-without-chain"],
)
def test_ended_at_never_started_is_none(drop: service.PublicDrop) -> None:
    assert service.ended_at(drop, CANCELLED_AT) is None


def test_cancel_time_read_only_after_a_start() -> None:
    """Security review MINOR 1: the audit read runs only where `endedAt` needs it."""
    assert service.has_cancel_time(_drop("CANCELLED"))
    assert not service.has_cancel_time(_drop("CANCELLED", genesis=None))
    assert not any(service.has_cancel_time(_drop(s)) for s in ("AWARDED", "NO_WINNER", "POSTPONED"))


def test_no_winner_fields_are_all_none() -> None:
    assert service._winner(None, "+251 9•• ••• •12") == dict.fromkeys(service.WINNER_FIELDS)


# ------------------------------------------------------------------ B21b: the bid log while the drop runs
FORBIDDEN = ProblemError("FORBIDDEN", 403, "account is not active")
STALE = ProblemError("UNAUTHENTICATED", 401, "a valid access token is required")


@pytest.mark.parametrize(
    "status", ["SCHEDULED", "AWARDED", "NO_WINNER", "FULFILLED", "FORFEITED", "CANCELLED", "POSTPONED"]
)
@pytest.mark.parametrize(
    "reader", [None, STALE, FORBIDDEN, uuid.uuid4()], ids=["none", "stale", "forbidden", "user"]
)
async def test_the_reader_is_ignored_unless_the_drop_runs(status: str, reader: service.Reader) -> None:
    await service.check_reader(NO_CONN, _drop(status), reader)  # no statement: NO_CONN is never used


@pytest.mark.parametrize("status", ["LIVE", "PAUSED", "CLOSED"])  # CLOSED: unlisted, closed
async def test_a_running_drop_needs_a_session(status: str) -> None:
    with pytest.raises(ProblemError) as caught:
        await service.check_reader(NO_CONN, _drop(status), None)
    assert (caught.value.status, caught.value.code.value) == (401, "UNAUTHENTICATED")


@pytest.mark.parametrize("status", ["LIVE", "PAUSED", "CLOSED"])  # CLOSED: unlisted, closed
@pytest.mark.parametrize("problem", [STALE, FORBIDDEN], ids=["stale", "forbidden"])
async def test_a_running_drop_raises_the_headers_problem(status: str, problem: ProblemError) -> None:
    with pytest.raises(ProblemError) as caught:
        await service.check_reader(NO_CONN, _drop(status), problem)
    assert caught.value is problem


@pytest.mark.parametrize("status", [s for s in STATUSES if s != "DRAFT"])  # DRAFT is 404 before any of it
async def test_every_status_is_classified(status: str) -> None:
    """Security review NIT 1: the rule is two allow-lists, so a status nobody listed (CLOSED, or one added
    later) is its players' and 409, never public by default."""
    public_page = status in ("SCHEDULED", *service.RESULT_STATUSES)
    assert (status in service.PUBLIC_BID_LOG_STATUSES) is public_page
    assert (status in service.LOG_CSV_STATUSES) is (status in service.RESULT_STATUSES)
    if not public_page:
        with pytest.raises(ProblemError):
            await service.check_reader(NO_CONN, _drop(status), None)
    assert ("LIVE" in service.PUBLIC_BID_LOG_STATUSES, "PAUSED" in service.LOG_CSV_STATUSES) == (False, False)
