"""B23a: `GET /winners`' cursor and `q`, the pure parts (plan §1.1, criteria 3 and 7)."""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st
from sqlalchemy.exc import DBAPIError

from app.modules.public_log import repo, service
from app.shared.errors import ProblemError

DROP = uuid.UUID("0190f000-0000-7000-8000-000000000001")
CLOSED = datetime(2026, 11, 27, 17, 52, 6, 120_000, tzinfo=UTC)


def _raw(value: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()


def _canon(value: object) -> str:
    """As the server writes a cursor (compact JSON, no padding), so only the value differs."""
    raw = json.dumps(value, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _problem(exc: pytest.ExceptionInfo[ProblemError], name: str) -> None:
    assert exc.value.status == 422 and exc.value.code.value == "VALIDATION"
    assert [e["loc"] for e in exc.value.extra["errors"]] == [["query", name]]


def test_cursor_round_trip() -> None:
    cursor = service.encode_winners_cursor(CLOSED, DROP)
    assert len(cursor) <= service.CURSOR_MAX_LEN and "=" not in cursor
    assert service.decode_winners_cursor(cursor) == (CLOSED, DROP)
    assert cursor == _canon({"c": 1_795_801_926_120, "i": str(DROP)})  # opaque to clients all the same


@given(ms=st.integers(0, 4_102_444_800_000), drop=st.uuids())
def test_cursor_round_trip_any(ms: int, drop: uuid.UUID) -> None:
    closed = datetime.fromtimestamp(ms / 1000, tz=UTC).replace(microsecond=(ms % 1000) * 1000)
    assert service.decode_winners_cursor(service.encode_winners_cursor(closed, drop)) == (closed, drop)


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "!!!",
        "not-base64-json",
        _raw([1, 2]),
        _raw({"c": 1}),
        _raw({"i": str(DROP)}),
        _raw({"c": "1", "i": str(DROP)}),
        _raw({"c": 1.5, "i": str(DROP)}),
        _raw({"c": True, "i": str(DROP)}),
        _raw({"c": -1, "i": str(DROP)}),
        _raw({"c": 4_102_444_800_001, "i": str(DROP)}),
        _raw({"c": 10**30, "i": str(DROP)}),
        _raw({"c": 1, "i": "not-a-uuid"}),
        _raw({"c": 1, "i": 7}),
        _raw({"c": 1, "i": str(DROP), "x": 1}),
        _raw({"b": "results", "s": 1, "i": str(DROP)}),  # a `GET /drops` cursor isn't a winners one
        base64.urlsafe_b64encode(b"\xff\xfe").decode(),
        "A" * (service.CURSOR_MAX_LEN + 1),
        # security review NIT 1: only this server's own spelling, not one that decodes the same
        service.encode_winners_cursor(CLOSED, DROP) + "!",  # a character outside the alphabet, dropped
        service.encode_winners_cursor(CLOSED, DROP) + "==",  # padding
        _canon({"c": 1, "i": "{" + str(DROP) + "}"}),
        _canon({"c": 1, "i": str(DROP).replace("-", "")}),
        _canon({"c": 1, "i": "urn:uuid:" + str(DROP)}),
        _canon({"c": 1, "i": str(DROP).upper()}),
        _canon({"i": str(DROP), "c": 1}),  # another key order
        _raw({"c": 1, "i": str(DROP)}),  # other separators
        base64.urlsafe_b64encode(b"\xef\xbb\xbf" + json.dumps({"c": 1, "i": str(DROP)}).encode()).decode(),
    ],
)
def test_bad_cursor_is_422(cursor: str) -> None:
    with pytest.raises(ProblemError) as exc:
        service.decode_winners_cursor(cursor)
    _problem(exc, "cursor")


@pytest.mark.parametrize(
    ("q", "pattern", "code"),
    [
        ("iphone", "%iphone%", None),
        ("  Galaxy S24  ", "%Galaxy S24%", None),
        ("100%", "%100\\%%", None),
        ("a_b", "%a\\_b%", None),
        ("back\\slash", "%back\\\\slash%", None),
        ("DR-7K2Q9", "%DR-7K2Q9%", "DR-7K2Q9"),
        ("dr-7k2q9", "%dr-7k2q9%", "DR-7K2Q9"),
        ("7K2Q9", "%7K2Q9%", "DR-7K2Q9"),
        ("ቴሌቪዥን", "%ቴሌቪዥን%", None),
        ("7K2", "%7K2%", None),  # a part of a code isn't a code
    ],
)
def test_search_pattern_and_code(q: str, pattern: str, code: str | None) -> None:
    assert service.winners_search(q) == (pattern, code)


def test_like_pattern_escapes() -> None:
    """Each LIKE special is escaped once (the statement says `ESCAPE '\\'`), so `%`, `_` and `\\` match
    themselves and nothing else does."""
    pattern, _ = service.winners_search("%_\\")
    assert pattern == "%\\%\\_\\\\%"


@pytest.mark.parametrize(
    "q",
    [
        "",
        " ",
        "\t\n ",
        "a\x00b",
        "a\x1fb",
        "a\x7fb",
        "a\x85b",
        "a\u200bb",  # zero width space (Cf): security review NIT 2
        "a\u202eb",  # a bidi override
        "\ufeffgalaxy",  # a byte-order mark
        "x" * (service.Q_MAX_LEN + 1),
    ],
)
def test_bad_q_is_422(q: str) -> None:
    with pytest.raises(ProblemError) as exc:
        service.winners_search(q)
    _problem(exc, "q")


def test_a_phone_number_is_only_a_name_search() -> None:
    """O23: a phone number is never read as anything but text to find in product names; it is not a code."""
    for phone in ("+251911234567", "251911234567", "0911234567", "911234567", "+251 9•• ••• •67", "67"):
        pattern, code = service.winners_search(phone)
        assert code is None and pattern.startswith("%") and pattern.endswith("%")


async def test_limit_is_checked() -> None:
    with pytest.raises(ValueError, match="limit"):
        await service.winners(None, limit=0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="limit"):
        await service.winners(None, limit=service.WINNERS_PAGE + 1)  # type: ignore[arg-type]


# ------------------------------------------------------------------ B37: the chips' cursor, stats and filters
KIT = ("kind", "kit")
PHONES = ("category", "PHONE")


@pytest.mark.parametrize("chip", [KIT, PHONES, ("category", "GAMING")])
def test_b37_cursor_carries_the_filter(chip: tuple[str, str]) -> None:
    cursor = service.encode_winners_cursor(CLOSED, DROP, chip)  # type: ignore[arg-type]
    assert cursor == _canon({"c": 1_795_801_926_120, "i": str(DROP), "f": f"{chip[0]}:{chip[1]}"})
    assert service.decode_winners_cursor(cursor, chip) == (CLOSED, DROP)  # type: ignore[arg-type]
    # no filter: no `f`, the spelling of every cursor before 0.13.46 (those keep paging)
    assert service.encode_winners_cursor(CLOSED, DROP) == _canon({"c": 1_795_801_926_120, "i": str(DROP)})


@pytest.mark.parametrize(
    ("made_with", "read_with"),
    [(KIT, None), (None, KIT), (PHONES, None), (None, PHONES), (KIT, PHONES), (PHONES, ("category", "TV"))],
)
def test_b37_cursor_from_another_filter_422(made_with: object, read_with: object) -> None:
    cursor = service.encode_winners_cursor(CLOSED, DROP, made_with)  # type: ignore[arg-type]
    with pytest.raises(ProblemError) as exc:
        service.decode_winners_cursor(cursor, read_with)  # type: ignore[arg-type]
    _problem(exc, "cursor")


@pytest.mark.parametrize(
    "cursor",
    [
        _canon({"c": 1, "i": str(DROP), "f": None}),  # not this server's spelling of "no filter"
        _canon({"c": 1, "i": str(DROP), "f": "kind:kit", "x": 1}),
        _canon({"c": 1, "i": str(DROP), "f": 7}),
    ],
)
def test_b37_odd_filter_member_422(cursor: str) -> None:
    for chip in (None, KIT):
        with pytest.raises(ProblemError) as exc:
            service.decode_winners_cursor(cursor, chip)  # type: ignore[arg-type]
        _problem(exc, "cursor")


def test_b37_one_chip_at_a_time() -> None:
    assert service.winners_chip(None, None) is None
    assert service.winners_chip("PHONE", None) == PHONES
    assert service.winners_chip(None, "kit") == KIT
    with pytest.raises(ProblemError) as exc:
        service.winners_chip("PHONE", "kit")
    _problem(exc, "kind")


def _group(
    kind: str = "PRODUCT",
    category: str = "PHONE",
    *,
    shown: int = 1,
    won: int | None = None,
    value: int | Decimal = 0,
    entry: int = 0,
    spent: int = 0,
) -> SimpleNamespace:
    return SimpleNamespace(
        kind=kind,
        category=category,
        shown=shown,
        won=shown if won is None else won,
        value_santim=value,
        entry_santim=entry,
        spent_santim=spent,
    )


def test_b37_stats_from_ten_winners() -> None:
    """The owner's "From 10 winners": null at 9 qualifying winners, set at 10."""
    nine = [_group(shown=9, value=9_000, entry=900, spent=90)]
    stats, filters = service.winners_overview(nine)
    assert stats is None and filters == [{"category": "PHONE", "count": 9}]
    ten = [_group(shown=9, value=9_000, entry=900, spent=90), _group("KIT", "GAMING", value=1_000, entry=100)]
    stats, _ = service.winners_overview(ten)
    assert stats == {"prizesWon": 10, "totalPrizeValueSantim": 10_000, "averageSpentSantim": 109}
    assert service.STATS_MIN_WINNERS == 10


def test_b37_forfeited_in_chips_not_stats() -> None:
    """ "Awarded + delivered only": 12 rows shown, 2 forfeited → 10 won; the chips count all 12."""
    groups = [_group(shown=12, won=10, value=10_000, entry=1_000, spent=500)]
    stats, filters = service.winners_overview(groups)
    assert stats == {"prizesWon": 10, "totalPrizeValueSantim": 10_000, "averageSpentSantim": 150}
    assert filters == [{"category": "PHONE", "count": 12}]
    # 10 shown, one forfeited: 9 won, no stats row
    assert service.winners_overview([_group(shown=10, won=9)])[0] is None


def test_b37_unpriced_drops_still_count_as_won() -> None:
    """A group's `value_santim` is already the SQL sum without its null prices (the integration test
    `test_b37_stats_and_filters_over_the_list` feeds a real null); its drops all count in `prizesWon`."""
    stats, _ = service.winners_overview([_group(shown=10, value=50_000)])
    assert stats is not None and (stats["prizesWon"], stats["totalPrizeValueSantim"]) == (10, 50_000)


def test_b37_a_decimal_sum_fails_loudly() -> None:
    """Money NIT 1: a sum that comes back as a Decimal (a lost bigint cast) is refused, never rounded."""
    with pytest.raises(TypeError):
        service.winners_overview([_group(shown=10, value=Decimal(5))])


@pytest.mark.parametrize(("spent", "average"), [(15, 2), (14, 1), (25, 3), (5, 1)])
def test_b37_average_rounds_half_up(spent: int, average: int) -> None:
    """Σ winnerSpentSantim ÷ 10, half up: 1.5 → 2, 1.4 → 1, 2.5 → 3, 0.5 → 1. Entry and bid fees count."""
    stats, _ = service.winners_overview([_group(shown=10, entry=spent - spent // 2, spent=spent // 2)])
    assert stats is not None and stats["averageSpentSantim"] == average
    assert all(type(v) is int for v in stats.values())


def test_b37_filters_order_and_kits() -> None:
    groups = [
        _group("PRODUCT", "TV", shown=3),
        _group("KIT", "GAMING", shown=2),
        _group("KIT", "CAFE", shown=2),  # kits sum under `kind`, never under their category
        _group("PRODUCT", "GAMING", shown=1),  # a GAMING product is under GAMING
        _group("PRODUCT", "PHONE", shown=3),
        _group("PRODUCT", "APPLIANCE", shown=4),
        _group("PRODUCT", "OTHER", shown=0),  # zeros left out
    ]
    _, filters = service.winners_overview(groups)
    assert filters == [
        {"category": "APPLIANCE", "count": 4},  # a tie with kit: categories first (plan D3)
        {"kind": "kit", "count": 4},
        {"category": "PHONE", "count": 3},  # PHONE before TV: the contract's order
        {"category": "TV", "count": 3},
        {"category": "GAMING", "count": 1},
    ]
    assert service.winners_overview([]) == (None, [])


def test_b37_unknown_category_sorts_last_among_ties() -> None:
    _, filters = service.winners_overview(
        [_group("PRODUCT", "ZZZ"), _group("KIT", "X"), _group("PRODUCT", "TV")]
    )
    assert filters == [
        {"category": "TV", "count": 1},
        {"kind": "kit", "count": 1},
        {"category": "ZZZ", "count": 1},
    ]


class _Conn:
    """Stands in for the snapshot's connection (`repo.winner_groups` is replaced): counts savepoints."""

    def __init__(self) -> None:
        self.savepoints = 0

    @asynccontextmanager
    async def begin_nested(self) -> AsyncIterator[None]:
        self.savepoints += 1
        yield


class _DriverError(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


def _db_error(sqlstate: str) -> DBAPIError:
    return DBAPIError("SELECT …", {}, _DriverError(sqlstate))


async def test_b37_overview_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Plan D1: kept `ttl_s` by the injected clock, recounted after; ttl 0 always recounts."""
    calls: list[object] = []

    async def groups(conn: object) -> list[SimpleNamespace]:
        calls.append(conn)
        return [_group(shown=len(calls))]

    monkeypatch.setattr(repo, "winner_groups", groups)
    now = [100.0]
    copy = service.OverviewCopy(ttl_s=10, clock=lambda: now[0])
    conn = _Conn()
    first = await copy.get(conn)  # type: ignore[arg-type]
    now[0] = 109.9
    assert await copy.get(conn) == first and len(calls) == 1  # type: ignore[arg-type]
    now[0] = 110.0
    assert (await copy.get(conn))[1] == [{"category": "PHONE", "count": 2}]  # type: ignore[arg-type]
    assert len(calls) == 2
    always = service.OverviewCopy(ttl_s=0, clock=lambda: 5.0)
    await always.get(conn)  # type: ignore[arg-type]
    await always.get(conn)  # type: ignore[arg-type]
    assert len(calls) == 4
    assert service.OVERVIEW_TTL_S == 10.0


async def test_b37_overview_survives_a_slow_count(monkeypatch: pytest.MonkeyPatch) -> None:
    """Security MINOR 1: past the time limit (57014) the page gets the last good copy (nulls without one) and
    nobody recounts for `ttl_s`; any other database error is raised; an older count never replaces a newer."""
    fail: list[str | None] = ["57014"]
    calls = 0

    async def groups(conn: object) -> list[SimpleNamespace]:
        nonlocal calls
        calls += 1
        if fail[0] is not None:
            raise _db_error(fail[0])
        return [_group(shown=calls)]

    monkeypatch.setattr(repo, "winner_groups", groups)
    now = [0.0]
    copy = service.OverviewCopy(ttl_s=10, clock=lambda: now[0])
    conn = _Conn()
    assert await copy.get(conn) == (None, None) and calls == 1  # type: ignore[arg-type]
    now[0] = 9.9
    assert await copy.get(conn) == (None, None) and calls == 1  # type: ignore[arg-type]  # no retry
    now[0], fail[0] = 10.0, None
    good = await copy.get(conn)  # type: ignore[arg-type]
    assert good[1] == [{"category": "PHONE", "count": 2}] and calls == 2
    now[0], fail[0] = 25.0, "57014"
    assert await copy.get(conn) == good and calls == 3  # type: ignore[arg-type]  # the last good copy
    now[0], fail[0] = 40.0, "40001"
    with pytest.raises(DBAPIError):
        await copy.get(conn)  # type: ignore[arg-type]
    assert conn.savepoints == 4
