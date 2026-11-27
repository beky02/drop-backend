from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.core.clock import DEFAULT_PHASES, Phase
from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.hashchain import h0, hn, is_canonical_handle, iso_ms
from app.core.money import Santim
from tests.golden._golden import HASH_CASE_PHASES

DROP = "0192f3a0-0000-7000-8000-000000000001"
START = "2026-12-01T17:00:00.000Z"
PREV = "ae6d72757b0348fb57bd4a06a4110b28d8185f6688ec7de310cdb6a16a795cec"
AT = "2026-12-01T17:00:12.345Z"


def test_iso_ms_truncates_and_converts_to_utc() -> None:
    assert iso_ms(datetime(2026, 12, 1, 17, 0, 12, 345_999, tzinfo=UTC)) == "2026-12-01T17:00:12.345Z"
    assert iso_ms(datetime(2026, 12, 1, 20, 0, tzinfo=timezone(timedelta(hours=3)))) == START
    assert iso_ms(datetime(33, 1, 2, 3, 4, 5, 6_000, tzinfo=UTC)) == "0033-01-02T03:04:05.006Z"


def test_iso_ms_rejects_naive() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        iso_ms(datetime(2026, 12, 1, 17, 0))  # noqa: DTZ001 — deliberately naive


def test_h0_depends_on_every_input() -> None:
    base = h0(DROP, START, DEFAULT_LADDER_SANTIM, DEFAULT_PHASES)
    assert len(base) == 64
    assert h0("0192f3a0-0000-7000-8000-000000000002", START, DEFAULT_LADDER_SANTIM, DEFAULT_PHASES) != base
    assert h0(DROP, "2026-12-01T17:00:00.001Z", DEFAULT_LADDER_SANTIM, DEFAULT_PHASES) != base
    assert h0(DROP, START, DEFAULT_LADDER_SANTIM[:9], DEFAULT_PHASES) != base
    assert h0(DROP, START, DEFAULT_LADDER_SANTIM, (*DEFAULT_PHASES[:3], Phase(2700, 31))) != base


@pytest.mark.parametrize(
    "bad_iso",
    [
        "2026-12-01T17:00:00Z",  # no milliseconds
        "2026-12-01T17:00:00.000000Z",  # microseconds
        "2026-12-01T17:00:00.000+00:00",  # offset instead of Z
        "2026-12-01 17:00:00.000Z",
        "2026-13-01T17:00:00.000Z",  # impossible month
        "2026-02-30T17:00:00.000Z",  # impossible day
        "٢٠٢٦-12-01T17:00:00.000Z",  # non-ASCII digits
    ],
)
def test_non_canonical_iso_rejected(bad_iso: str) -> None:
    with pytest.raises(ValueError, match="ISO"):
        h0(DROP, bad_iso, DEFAULT_LADDER_SANTIM, DEFAULT_PHASES)
    with pytest.raises(ValueError, match="ISO"):
        hn(PREV, DROP, 1, "Abel_77", 1, bad_iso)


@pytest.mark.parametrize(
    "bad_drop", ["0192F3A0-0000-7000-8000-000000000001", "0192f3a0000070008000000000000001", ""]
)
def test_non_canonical_drop_id_rejected(bad_drop: str) -> None:
    with pytest.raises(ValueError, match="drop_id"):
        h0(bad_drop, START, DEFAULT_LADDER_SANTIM, DEFAULT_PHASES)
    with pytest.raises(ValueError, match="drop_id"):
        hn(PREV, bad_drop, 1, "Abel_77", 1, AT)


@pytest.mark.parametrize("bad_prev", [PREV.upper(), PREV[:-1], PREV + "0", "z" * 64, ""])
def test_bad_prev_rejected(bad_prev: str) -> None:
    with pytest.raises(ValueError, match="prev"):
        hn(bad_prev, DROP, 1, "Abel_77", 1, AT)


@pytest.mark.parametrize("bad_handle", ["", "Abel|77", "|"])
def test_ambiguous_handle_rejected(bad_handle: str) -> None:
    with pytest.raises(ValueError, match="handle"):
        hn(PREV, DROP, 1, bad_handle, 1, AT)


@pytest.mark.parametrize(("seq", "bid_number"), [(0, 1), (-1, 1), (1, 0), (1, 11)])
def test_seq_and_bid_number_ranges(seq: int, bid_number: int) -> None:
    with pytest.raises(ValueError, match=r"seq|bid_number"):
        hn(PREV, DROP, seq, "Abel_77", bid_number, AT)


def test_canonical_strings_are_pinned() -> None:
    """The exact bytes behind golden rows 0 and 1, so B11's verifier and the TS port have a spec."""
    ladder, phases = (
        "200,300,500,800,1000,1500,2000,2500,3000,4000",
        "[[0,300],[1200,180],[2100,60],[2700,30]]",
    )
    genesis = f"{DROP}|{START}|{ladder}|{phases}"
    assert (
        h0(DROP, START, DEFAULT_LADDER_SANTIM, HASH_CASE_PHASES)
        == hashlib.sha256(genesis.encode()).hexdigest()
    )
    first = f"{PREV}|{DROP}|1|Abel_77|1|{AT}"
    assert hn(PREV, DROP, 1, "Abel_77", 1, AT) == hashlib.sha256(first.encode()).hexdigest()


def test_unicode_handle_hashes_as_utf8() -> None:
    expected = hashlib.sha256(f"{PREV}|{DROP}|1|አበበ_7|1|{AT}".encode()).hexdigest()
    assert hn(PREV, DROP, 1, "አበበ_7", 1, AT) == expected


@pytest.mark.parametrize("handle", ["Abel_77", "Abel-77", "አበበ_7", "Ab\u00e9l", "a" * 64])
def test_canonical_handles_accepted(handle: str) -> None:
    assert is_canonical_handle(handle)


@pytest.mark.parametrize(
    "handle",
    [
        "Abe\u0301l",  # NFD: same glyphs as "Abél", different bytes
        "Abel\n77",
        "Abel\t77",
        "Abel\x0077",
        "\ufeffAbel",  # BOM
        "Ab\u200bel",  # zero-width space
        "Abel\u202e77",  # right-to-left override
        " Abel",
        "Abel ",
        "Ab el",
        "Ab\u00a0el",  # no-break space
        "Ab\ue000el",  # private use
        "a" * 65,
    ],
)
def test_non_canonical_handles_rejected(handle: str) -> None:
    assert not is_canonical_handle(handle)
    with pytest.raises(ValueError, match="handle"):
        hn(PREV, DROP, 1, handle, 1, AT)


def test_non_str_handle_is_not_canonical() -> None:
    assert not is_canonical_handle(77)  # type: ignore[arg-type]


@pytest.mark.parametrize(("seq", "bid_number"), [(True, 1), (1.5, 1), (1, True), (1, 1.0)])
def test_seq_and_bid_number_must_be_int(seq: int, bid_number: int) -> None:
    # str(True) == "True" and str(1.0) == "1.0" would hash differently from the int the verifier sees
    with pytest.raises(TypeError):
        hn(PREV, DROP, seq, "Abel_77", bid_number, AT)


@pytest.mark.parametrize(
    ("ladder", "phases", "error"),
    [
        ([], DEFAULT_PHASES, ValueError),
        ([Santim(-1)], DEFAULT_PHASES, ValueError),
        ([True, Santim(300)], DEFAULT_PHASES, TypeError),
        ([200.0], DEFAULT_PHASES, TypeError),
        (DEFAULT_LADDER_SANTIM, [], ValueError),
        (DEFAULT_LADDER_SANTIM, [Phase(0, 300.0)], TypeError),  # type: ignore[arg-type]
        (DEFAULT_LADDER_SANTIM, [Phase(True, 300)], TypeError),
    ],
)
def test_h0_rules_must_be_canonical(
    ladder: list[Santim], phases: list[Phase], error: type[Exception]
) -> None:
    with pytest.raises(error):
        h0(DROP, START, ladder, phases)


@pytest.mark.parametrize("value", [None, 7, b"x"])
def test_non_str_fields_rejected(value: object) -> None:
    with pytest.raises(ValueError, match="prev"):
        hn(value, DROP, 1, "Abel_77", 1, AT)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="drop_id"):
        hn(PREV, value, 1, "Abel_77", 1, AT)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="ISO"):
        hn(PREV, DROP, 1, "Abel_77", 1, value)  # type: ignore[arg-type]


def test_iso_ms_out_of_range_is_value_error() -> None:
    edge = datetime.max.replace(tzinfo=timezone(timedelta(hours=-3)))
    with pytest.raises(ValueError, match="out of range"):
        iso_ms(edge)
