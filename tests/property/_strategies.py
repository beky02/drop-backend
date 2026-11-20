from __future__ import annotations

from hypothesis import strategies as st

from app.core.clock import Phase
from app.core.money import Santim
from app.core.refunds import RefundableTopup


@st.composite
def valid_phases(draw: st.DrawFn) -> tuple[Phase, ...]:
    """First phase at 0 s, strictly increasing boundaries, positive resets (any order of lengths)."""
    starts = draw(st.lists(st.integers(1, 20_000), unique=True, max_size=5))
    from_s = [0, *sorted(starts)]
    resets = draw(st.lists(st.integers(1, 900), min_size=len(from_s), max_size=len(from_s)))
    return tuple(Phase(f, r) for f, r in zip(from_s, resets, strict=True))


def any_phases() -> st.SearchStrategy[list[Phase]]:
    """Anything non-empty, unsorted and negative included (the reference defines behaviour for all of it)."""
    pair = st.builds(Phase, st.integers(-10_000, 20_000), st.integers(-10, 900))
    return st.lists(pair, min_size=1, max_size=6)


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
