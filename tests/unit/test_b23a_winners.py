"""B23a: `GET /winners`' cursor and `q`, the pure parts (plan §1.1, criteria 3 and 7)."""

from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modules.public_log import service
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
