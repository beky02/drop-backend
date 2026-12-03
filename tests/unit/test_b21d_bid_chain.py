"""B21d: the bid chain's deadline in force across a pause (`invariants.service`), without a database. B21i: a
resume whose audit rows carry `lastSeq` (B21f) is placed by it.

`_deadline_in_force` is the rule; `_pair_resumes` reads a drop's resumes from its pause and resume audit rows.
Random honest histories are in `tests/property/test_b21d_bid_chain_props.py`; the database runs in
`tests/integration/test_b15_clock_step.py` (B21d's and B21i's sections).

B21i (plan §0): the rows have `_PAUSES_SQL`'s two new columns (`lastSeq`, `resumedAt`; `None` = a row from
before B21f) and a resume its position (`None` = placed by time). B21d's cases and verdicts are unchanged.

B12d: the rows are `_CLOCK_SQL`'s (two more columns: the resume's `pausedTotalMs`, the start's `startedAt`)
and a resume carries the paused total (`Resume.paused_total_ms`); a resume without a readable one extends
nothing. The recompute and the first bid are `tests/unit/test_b12d_bid_chain.py`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.core.hashchain import iso_ms
from app.modules.invariants.service import Resume, _deadline_in_force, _pair_resumes

T = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
S = timedelta(seconds=1)


def test_no_resume_keeps_the_previous_deadline() -> None:
    assert _deadline_in_force(T + 300 * S, T, T + 10 * S, (), seq=2) == T + 300 * S


def test_a_resume_between_the_bids_sets_the_deadline() -> None:
    resumes = [Resume(T + 600 * S, T + 900 * S, None, 0)]
    assert _deadline_in_force(T + 300 * S, T, T + 601 * S, resumes, seq=2) == T + 900 * S


def test_both_ends_are_inclusive() -> None:
    assert (
        _deadline_in_force(T + 300 * S, T, T + 9 * S, [Resume(T, T + 400 * S, None, 0)], seq=2) == T + 400 * S
    )
    resumes = [Resume(T + 9 * S, T + 500 * S, None, 0)]
    assert _deadline_in_force(T + 300 * S, T, T + 9 * S, resumes, seq=2) == T + 500 * S


def test_resumes_outside_the_gap_extend_nothing() -> None:
    resumes = [Resume(T - S, T + 900 * S, None, 0), Resume(T + 10 * S, T + 900 * S, None, 0)]
    assert _deadline_in_force(T + 300 * S, T, T + 9 * S, resumes, seq=2) == T + 300 * S


def test_the_larger_deadline_wins() -> None:
    """Two pauses between the bids: the later resume's deadline; never below the previous bid's."""
    resumes = [Resume(T + 100 * S, T + 700 * S, None, 0), Resume(T + 800 * S, T + 1200 * S, None, 0)]
    assert _deadline_in_force(T + 300 * S, T, T + 801 * S, resumes, seq=2) == T + 1200 * S
    resumes = [Resume(T + 5 * S, T + 200 * S, None, 0)]
    assert _deadline_in_force(T + 300 * S, T, T + 9 * S, resumes, seq=2) == T + 300 * S


# ------------------------------------------------------------------ B21i: a resume placed by its `lastSeq`
def test_a_placed_resume_counts_for_the_next_bid_only() -> None:
    """A resume with `lastSeq = 3` lies between bid 3 and bid 4: it raises bid 4's bound and no other bid's,
    whatever the times say. One placed after the drop's last bid (no bid `lastSeq + 1`) raises none (plan §0,
    criterion 4's "past the drop's last seq")."""
    resumes = [Resume(T + 5 * S, T + 900 * S, 3, 0)]
    for seq in range(1, 8):
        found = _deadline_in_force(T + 300 * S, T, T + 9 * S, resumes, seq=seq)
        assert found == (T + 900 * S if seq == 4 else T + 300 * S), seq


def test_a_bid_forged_past_a_following_resume_isnt_excused() -> None:
    """Criterion 1 (B21d report §7): bid 2 forged (and re-hashed) to 1 s after the resume that follows it
    (`lastSeq` 2). By time alone that resume lies between bid 1 and bid 2, and its deadline excused bid 2; by
    position it is bid 3's, so bid 2 has the first resume's deadline, and is late."""
    first, second = (T + 600 * S, T + 900 * S), (T + 1800 * S, T + 2100 * S)
    forged = T + 1801 * S
    placed = [Resume(*first, 1, 0), Resume(*second, 2, 0)]
    assert _deadline_in_force(T + 300 * S, T, forged, placed, seq=2) == T + 900 * S
    by_time = [Resume(*first, None, 0), Resume(*second, None, 0)]
    assert _deadline_in_force(T + 300 * S, T, forged, by_time, seq=2) == T + 2100 * S  # B21d: excused


def test_a_placed_resume_counts_only_in_its_window() -> None:
    """D1 = both: two resumes between bids 1 and 2 by position, the second after a pause longer than the time
    left. Bid 2 forged to between the first resume's deadline and the second resume: by time only the first
    lies before it, so the second's later deadline doesn't count (position alone would excuse the bid)."""
    resumes = [Resume(T + 100 * S, T + 400 * S, 1, 0), Resume(T + 1000 * S, T + 1300 * S, 1, 0)]
    assert _deadline_in_force(T + 300 * S, T, T + 500 * S, resumes, seq=2) == T + 400 * S


def test_a_placed_resume_in_a_bids_millisecond_is_the_next_bids() -> None:
    """A pause and its resume in bid 2's own millisecond, after it (`lastSeq` 2). By time alone it raised bid
    2's bound (B21d's carve-out: `_deadline_in_force`'s docstring); by position it is bid 3's only."""
    resumes = [Resume(T + 9 * S, T + 900 * S, 2, 0)]
    assert _deadline_in_force(T + 300 * S, T, T + 9 * S, resumes, seq=2) == T + 300 * S
    assert _deadline_in_force(T + 309 * S, T + 9 * S, T + 9 * S, resumes, seq=3) == T + 900 * S
    by_time = [Resume(T + 9 * S, T + 900 * S, None, 0)]
    assert _deadline_in_force(T + 300 * S, T, T + 9 * S, by_time, seq=2) == T + 900 * S  # B21d


# -------------------------------------------------------------------------------------- reading the rows
def _paused(drop: str, at: object, last_seq: object = None) -> tuple[Any, ...]:
    pause = iso_ms(at) if isinstance(at, datetime) else at
    return (drop, "drop.paused", pause, None, None, last_seq, None, None, None)


_SAME: Any = object()  # B12d: a `pausedTotalMs` equal to the `pausedMs` (the drop's first pause)


def _resumed(
    drop: str,
    paused_ms: object,
    deadline: object,
    last_seq: object = None,
    resumed_at: object = None,
    total: object = _SAME,
) -> tuple[Any, ...]:
    resumed = iso_ms(resumed_at) if isinstance(resumed_at, datetime) else resumed_at
    total = paused_ms if total is _SAME else total
    return (drop, "drop.resumed", None, paused_ms, deadline, last_seq, resumed, total, None)


def test_a_resume_is_its_pause_plus_its_pause_length() -> None:
    found = _pair_resumes(
        [
            _paused("d1", T),
            _resumed("d1", "599000", iso_ms(T + 900 * S)),
            _paused("d1", T + 1000 * S),
            _resumed("d1", "2000", iso_ms(T + 1300 * S), total="601000"),
            _paused("d2", T),  # still paused (or cancelled while paused): no resume
        ]
    )
    first, second = (T + 599 * S, T + 900 * S, None, 599_000), (T + 1002 * S, T + 1300 * S, None, 601_000)
    assert found == {"d1": [first, second]}


@pytest.mark.parametrize(
    ("rows", "why"),
    [
        ([_resumed("d1", "1000", iso_ms(T))], "no pause before it"),
        ([_paused("d2", T), _resumed("d1", "1000", iso_ms(T))], "another drop's pause"),
        ([_paused("d1", T), _resumed("d1", None, iso_ms(T))], "no pausedMs"),
        ([_paused("d1", T), _resumed("d1", "1000", None)], "no deadlineAt"),
        ([_paused("d1", T), _resumed("d1", "1.5", iso_ms(T))], "a fractional pausedMs"),
        ([_paused("d1", T), _resumed("d1", "1000", "soon")], "a deadline that isn't a time"),
        ([_paused("d1", T), _resumed("d1", "1000", "2026-11-28T12:05:00")], "a naive deadline"),
        ([_paused("d1", None), _resumed("d1", "1000", iso_ms(T))], "a pause without a time"),
        ([_paused("d1", "2026-11-28T12:00:00"), _resumed("d1", "1000", iso_ms(T))], "a naive pause"),
        ([_paused("d1", T), _resumed("d1", "1" * 30, iso_ms(T))], "a pausedMs out of range"),
        ([_paused("d1", "9999-12-31T23:59:59.999Z"), _resumed("d1", "1000", iso_ms(T))], "past datetime.max"),
        ([_paused("d1", T), _resumed("d1", "1000", iso_ms(T), total=None)], "B12d: no pausedTotalMs"),
        ([_paused("d1", T), _resumed("d1", "1000", iso_ms(T), total="-1")], "B12d: a negative pausedTotalMs"),
        ([_paused("d1", T), _resumed("d1", "1000", iso_ms(T), total="1.5")], "B12d: a fractional total"),
        ([_paused("d1", T), _resumed("d1", "1000", iso_ms(T), total="1" * 5000)], "B12d: a total past int()"),
    ],
)
def test_an_unreadable_resume_extends_nothing(rows: list[tuple[Any, ...]], why: str) -> None:
    """Concurrency-clock MINOR 2: never an exception (the whole nightly report would be lost), never an
    extension."""
    assert _pair_resumes(rows).get("d1", []) == [], why


def _pair(pause_seq: object, resume_seq: object, resumed_at: object) -> list[tuple[Any, ...]]:
    """A pause at T and its resume 1 s later, with B21f's data as given."""
    return [
        _paused("d1", T, pause_seq),
        _resumed("d1", "1000", iso_ms(T + 300 * S), resume_seq, resumed_at),
    ]


def test_a_pair_with_b21f_data_is_placed() -> None:
    """B21f's rows: `lastSeq` on both (the drop's `last_seq` at each command), `resumedAt` = `pausedAt` +
    `pausedMs`. A resume before the first bid is placed after bid 0."""
    found = _pair_resumes(
        [
            *_pair("0", "0", T + S),
            _paused("d1", T + 10 * S, "3"),
            _resumed("d1", "0", iso_ms(T + 400 * S), "3", T + 10 * S, "1000"),  # in the pause's millisecond
        ]
    )
    assert found == {"d1": [(T + S, T + 300 * S, 0, 1000), (T + 10 * S, T + 400 * S, 3, 1000)]}


_UNREADABLE_POSITIONS: list[tuple[object, object, object, str]] = [
    ("1", None, None, "lastSeq on the pause only"),
    (None, "1", T + S, "lastSeq on the resume only"),
    ("1", "1", None, "lastSeq without resumedAt"),
    (None, None, T + S, "resumedAt without lastSeq"),
    ("1.5", "1.5", T + S, "a fractional lastSeq"),
    ("one", "one", T + S, "a lastSeq that isn't a number"),
    ("-1", "-1", T + S, "a negative lastSeq"),
    ("+1", "+1", T + S, "a signed lastSeq (review NIT 5)"),
    (" 1", " 1", T + S, "a lastSeq with a space"),
    ("1_0", "1_0", T + S, "a lastSeq with an underscore"),
    ("\u0661", "\u0661", T + S, "a lastSeq in non-ASCII digits"),
    ("1" * 5000, "1" * 5000, T + S, "a lastSeq past int()'s 4,300 digits"),
    ("1", "2", T + S, "the pause's and the resume's differ (a bid while paused)"),
    ("1", "1", T + S + timedelta(milliseconds=1), "D2: resumedAt isn't pausedAt + pausedMs"),
    ("1", "1", "2026-11-28T12:00:01", "a naive resumedAt"),
    ("1", "1", "soon", "a resumedAt that isn't a time"),
]


@pytest.mark.parametrize(
    ("pause_seq", "resume_seq", "resumed_at", "why"),
    _UNREADABLE_POSITIONS,
    ids=[case[3] for case in _UNREADABLE_POSITIONS],
)
def test_an_unreadable_position_extends_nothing(
    pause_seq: object, resume_seq: object, resumed_at: object, why: str
) -> None:
    """Criterion 4 (B21d MINOR 2's rule): a pair with B21f's data that can't be read is neither placed nor
    read by time. Never an exception, never an extension: its drop can be flagged, never excused."""
    assert _pair_resumes(_pair(pause_seq, resume_seq, resumed_at)).get("d1", []) == [], why


def test_an_unreadable_pair_doesnt_stop_the_next() -> None:
    """Criterion 4: a pair that can't be read is skipped; the drop's next pair and other drops' are read."""
    found = _pair_resumes(
        [
            *_pair("1", "2", T + S),  # mismatched: skipped
            _paused("d1", T + 10 * S, "2"),
            _resumed("d1", "1000", iso_ms(T + 400 * S), "2", T + 11 * S, "2000"),
            _paused("d2", T),
            _resumed("d2", "1000", iso_ms(T + 300 * S)),  # from before B21f: placed by time
        ]
    )
    assert found == {"d1": [(T + 11 * S, T + 400 * S, 2, 2000)], "d2": [(T + S, T + 300 * S, None, 1000)]}
