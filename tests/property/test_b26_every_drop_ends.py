"""B26a (ADR-020 §3): with no hard stop, every drop still ends, and a bid never shortens the clock.

A model of one LIVE drop through `core`: registrations (each with at most `len(ladder)` ≤ 10 bids) bid at
random moments before the deadline, the leader never bids twice in a row, and two admins now and then pause
and resume it. Each event goes through the same functions as the bid transaction and the admin resume. Once
nobody can bid (every other registration is out of bids), the clock runs out and the drop closes.

What ADR-020 §3 promises, counting live time only (pauses excluded):
- the drop ends: at most `len(ladder)` bids per registration however long the bidders keep at it, and
  `close_check` says CLOSE at the deadline;
- the deadline never moves earlier, through bids and resumes;
- each bid or resume moves the deadline to at most that moment plus the longest reset, so the drop closes at
  most `(1 + bids + resumes) × longest reset` of live time after its start (a bound in bids, not in time).
"""

from __future__ import annotations

from dataclasses import dataclass

from hypothesis import event, example, given, target
from hypothesis import strategies as st

from app.core.bidding import BidSlot, check_drop, check_member
from app.core.clock import (
    DEFAULT_PHASES,
    MS_PER_S,
    Phase,
    elapsed_since_start_ms,
    new_deadline,
    resume_deadline,
    start_deadline,
)
from app.core.fees import MAX_BIDS
from app.core.lifecycle import close_check, command_check
from app.core.money import Santim
from app.core.schedule import MAX_FROM_S, MAX_PHASES, MAX_RESET_S, MIN_RESET_S, validate_phases
from tests.property._settings import PROPERTY

OLD_STOP_MS = 10_800_000  # the 3 h safety stop B26a removed
OLD_MAX_PHASES = 8  # B26c: drops stored before it may have up to 8 phases, and they still run


@st.composite
def phase_lists(draw: st.DrawFn) -> tuple[Phase, ...]:
    """Every phase list a drop can run with: what admin create accepts since B26c (`validate_phases`: 1–5
    phases, starts within 3 h, resets from 10 s to an hour stepping down), and the wider lists stored before
    it (up to 8 phases, later starts, resets up to the old stop's 3 h); or the defaults (Last call 0:10 from
    60 min). B26c concurrency-clock MINOR 1: the old branch draws the long resets too."""
    if draw(st.booleans()):
        return DEFAULT_PHASES
    n = draw(st.integers(1, OLD_MAX_PHASES))
    old_reset_max = OLD_STOP_MS // MS_PER_S
    reset = st.one_of(st.integers(MIN_RESET_S, MAX_RESET_S), st.integers(MIN_RESET_S, old_reset_max))
    resets = sorted(draw(st.lists(reset, min_size=n, max_size=n)), reverse=True)
    starts = draw(st.lists(st.integers(1, 14_400), unique=True, min_size=n - 1, max_size=n - 1))
    phases = tuple(Phase(f, r) for f, r in zip([0, *sorted(starts)], resets, strict=True))
    today = (
        n <= MAX_PHASES
        and all(p.from_s <= MAX_FROM_S for p in phases)
        and all(p.reset_s <= MAX_RESET_S for p in phases)
    )
    assert (validate_phases(phases) == ("OK", None)) is today
    event("admin create today" if today else "stored before B26c")
    return phases


@dataclass(frozen=True)
class Tap:
    user: int  # index into the registrations (taken modulo their number)
    frac: int  # per-mille of the time left before the deadline at which it happens (0..999)
    pause_ms: int  # 0: no admin pause first; else two admins pause now and resume after this many ms


taps = st.builds(
    Tap,
    st.integers(0, 49),
    st.one_of(st.integers(0, 999), st.integers(950, 999)),  # often in the last moments: long drops
    st.one_of(st.just(0), st.just(0), st.just(0), st.integers(1, 86_400_000)),
)


def _can_bid(
    user: int, leader: int | None, used: list[int], ladder: tuple[Santim, ...], now: int, dl: int
) -> bool:
    """What core says, as the bid transaction asks it: the drop checks, then the member checks."""
    if check_drop("LIVE", now, dl, leader_is_me=user == leader) != "OK":
        return False
    return isinstance(check_member(True, used[user], ladder, min(used[user] + 1, MAX_BIDS)), BidSlot)


LONG_RUN = [Tap(user=u, frac=999, pause_ms=0) for u in range(12)]  # 12 bidders, each bid in the last moment


@PROPERTY
@example(phases=(Phase(0, 900),), ladder_len=10, registrations=12, script=LONG_RUN)  # ~30 h of live time
@given(
    phases=phase_lists(),
    ladder_len=st.integers(1, 10),
    registrations=st.integers(1, 12),
    script=st.lists(taps, min_size=1, max_size=200),
)
def test_every_drop_ends_and_no_bid_shortens_the_clock(
    phases: tuple[Phase, ...], ladder_len: int, registrations: int, script: list[Tap]
) -> None:
    ladder = tuple(Santim(100 * (i + 1)) for i in range(ladder_len))
    longest_ms = max(p.reset_s for p in phases) * MS_PER_S
    started = 1_800_000_000_000
    paused_total = 0
    deadline = start_deadline(started, phases)
    now = started
    used = [0] * registrations
    leader: int | None = None
    bids = resumes = refused = 0

    def live(at: int) -> int:  # live time at `at`, with the pauses so far excluded
        return elapsed_since_start_ms(started, paused_total, at)

    def ended(at: int) -> bool:  # core refuses every registration's next bid: the clock can only run out
        return not any(_can_bid(u, leader, used, ladder, at, deadline) for u in range(registrations))

    # First the script's taps (any registration, admins' pauses among them), then every registration in turn,
    # as long as core accepts a bid. Core's refusals (NO_BIDS_LEFT, ALREADY_LEADING) are the only filter, and
    # the budget fails the test if the bids never run out.
    budget = len(script) + (registrations * ladder_len + 1) * registrations
    for step in range(budget + 1):
        if step >= len(script) and ended(now):
            break
        assert step < budget, "the bids never ran out"
        first_pass = step < len(script)
        tap = script[step] if first_pass else Tap(user=step % registrations, frac=999, pause_ms=0)
        now = now + (deadline - now) * tap.frac // 1000  # before the deadline
        if tap.pause_ms and command_check("pause", "LIVE", now, deadline) == "OK":
            before, live_before, live_pause = deadline, live(deadline), live(now)
            resumed_at = now + tap.pause_ms
            paused_total, deadline = resume_deadline(started, paused_total, now, deadline, resumed_at, phases)
            assert deadline >= before + tap.pause_ms  # a resume never takes time away (and adds the pause)
            assert live_before <= live(deadline) <= max(live_before, live_pause + longest_ms)
            now = resumed_at
            resumes += 1
            continue
        user = tap.user % registrations
        if not _can_bid(user, leader, used, ladder, now, deadline):
            refused += 1
            continue
        before = deadline
        reset_s, deadline = new_deadline(started, paused_total, before, now, phases)
        assert deadline >= before  # a bid never shortens the clock
        assert deadline == max(before, now + reset_s * MS_PER_S)
        assert live(deadline) <= live(now) + longest_ms
        used[user] += 1
        leader = user
        bids += 1

    # nobody can bid: the clock runs out, and the close is due exactly at the deadline, never before
    assert ended(now)
    assert close_check("LIVE", deadline - 1, deadline) == "NOT_DUE"
    assert close_check("LIVE", deadline, deadline) == "CLOSE"
    assert bids <= registrations * ladder_len  # core gave nobody more than maxBids
    assert all(n <= ladder_len for n in used)
    assert live(deadline) <= (1 + bids + resumes) * longest_ms  # ADR-020 §3: a bound in bids, not time
    target(live(deadline) / longest_ms, label="live time at the close, in longest resets")
    event(f"bids per registration: {bids / registrations:.0f}")
    if refused:
        event("core refused a bid (NO_BIDS_LEFT or ALREADY_LEADING)")
    if resumes:
        event("paused and resumed")
    if live(deadline) > OLD_STOP_MS:
        event("ran past the old 3 h stop")
