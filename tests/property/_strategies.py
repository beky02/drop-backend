from __future__ import annotations

import unicodedata

from hypothesis import strategies as st

from app.core.clock import Phase
from app.core.hashchain import HANDLE_MAX_LEN
from app.core.money import Santim
from app.core.refunds import RefundableTopup


@st.composite
def valid_phases(draw: st.DrawFn) -> tuple[Phase, ...]:
    """First phase at 0 s, strictly increasing boundaries, positive resets (any order of lengths)."""
    starts = draw(st.lists(st.integers(1, 20_000), unique=True, max_size=5))
    from_s = [0, *sorted(starts)]
    resets = draw(st.lists(st.integers(1, 900), min_size=len(from_s), max_size=len(from_s)))
    return tuple(Phase(f, r) for f, r in zip(from_s, resets, strict=True))


@st.composite
def step_down_phases(draw: st.DrawFn) -> tuple[Phase, ...]:
    """Like the real drops: resets shrink phase by phase, boundaries within the first hour or two."""
    starts = draw(st.lists(st.integers(60, 7_200), unique=True, min_size=1, max_size=4))
    resets = draw(st.lists(st.integers(10, 600), min_size=len(starts) + 1, max_size=len(starts) + 1))
    resets.sort(reverse=True)  # non-increasing, like the PRD's 5:00 → 3:00 → 1:00 → 0:30
    return tuple(Phase(f, r) for f, r in zip([0, *sorted(starts)], resets, strict=True))


def any_phases() -> st.SearchStrategy[list[Phase]]:
    """Non-empty, unsorted and negative boundaries included (the reference defines behaviour for all of it).

    Resets are >= 1: core rejects a zero/negative reset, which no published drop can have.
    """
    pair = st.builds(Phase, st.integers(-10_000, 20_000), st.integers(1, 900))
    return st.lists(pair, min_size=1, max_size=6)


@st.composite
def broken_ladder_etb(draw: st.DrawFn) -> tuple[list[int], int]:
    """A valid ladder with exactly one guardrail broken, so every rejection code (and their order) is hit."""
    ladder, entry = draw(valid_ladder_etb())
    i = draw(st.integers(0, len(ladder) - 1))
    match draw(
        st.sampled_from(["length", "not_positive", "above_50", "decreasing", "step", "entry", "total"])
    ):
        case "length":
            ladder = ladder + [ladder[-1]] * (11 - len(ladder))
        case "not_positive":
            ladder[i] = draw(st.integers(-5, 0))
        case "above_50":
            ladder[i] = draw(st.integers(51, 120))
        case "decreasing" if len(ladder) > 1:
            ladder[i], ladder[-1] = ladder[-1], ladder[i] - 1 if ladder[i] > 1 else ladder[i]
            ladder.sort(reverse=True)
        case "step":
            ladder.append(min(50, ladder[-1] * 17 // 10 + 1))
        case "entry":
            entry = draw(st.one_of(st.integers(-5, -1), st.integers(51, 80)))
        case _:  # total
            ladder = [50, 50, 50, 50]
            entry = draw(st.integers(1, 50))
    return ladder, entry


@st.composite
def valid_ladder_etb(draw: st.DrawFn) -> tuple[list[int], int]:
    """A ladder + entry that satisfies every guardrail, built constructively (no rejection sampling)."""
    first = draw(st.integers(1, 50))
    ladder = [first]
    for _ in range(draw(st.integers(0, 9))):
        a = ladder[-1]
        ladder.append(draw(st.integers(a, min(50, a * 17 // 10))))
    entry = draw(st.integers(0, 50))
    while entry + sum(ladder) > 200:
        ladder.pop()
    return ladder, entry


@st.composite
def topups(draw: st.DrawFn) -> list[RefundableTopup]:
    n = draw(st.integers(0, 8))
    ids = draw(
        st.lists(st.text("0123456789abcdef", min_size=1, max_size=8), min_size=n, max_size=n, unique=True)
    )
    out = []
    for oid in ids:
        paid = draw(st.integers(0, 100_000))
        refunded = draw(st.integers(0, paid))
        out.append(RefundableTopup(oid, Santim(paid), Santim(refunded)))
    return out


def room(ts: list[RefundableTopup]) -> int:
    return sum(t.paid_santim - t.refunded_santim for t in ts)


def canonical_handles() -> st.SearchStrategy[str]:
    chars = st.characters(blacklist_categories=["C", "Z"], blacklist_characters="|")
    return st.text(chars, min_size=1, max_size=HANDLE_MAX_LEN).filter(
        lambda s: unicodedata.normalize("NFC", s) == s
    )
