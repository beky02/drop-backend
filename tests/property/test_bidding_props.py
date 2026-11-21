"""Random bid streams through the B06 decision order (TDD §10.3 properties).

A model of one LIVE drop: users (some not registered) tap at random times with a random idea of their next bid
number. Each tap goes through `check_drop` → `check_member` → `new_deadline`, exactly as the bid transaction
does under the drop lock. Properties: an accepted bid is registered, not the leader, before the deadline and
within the ladder; nobody gets more bids than the ladder has; nobody spends more than the ladder total; the
deadline never goes down and never passes the safety stop; the winner is the last accepted bid.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from hypothesis import event, given
from hypothesis import strategies as st

from app.core.bidding import BidSlot, check_drop, check_member, late_by_ms
from app.core.clock import DEFAULT_PHASES, Phase, hard_stop, new_deadline, start_deadline
from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.money import Santim
from tests.property._settings import PROPERTY
from tests.property._strategies import step_down_phases


@dataclass
class Member:
    registered: bool
    bids_used: int = 0
    spent: int = 0


@dataclass
class Drop:
    started_at: int
    phases: tuple[Phase, ...]
    max_s: int
    ladder: tuple[Santim, ...]
    deadline: int
    leader: int | None = None
    accepted: list[tuple[int, int]] = field(default_factory=list)  # (user, at)


ladders = st.one_of(
    st.just(DEFAULT_LADDER_SANTIM),
    st.lists(st.integers(1, 50), min_size=1, max_size=10).map(
        lambda fees: tuple(Santim(f * 100) for f in sorted(fees))
    ),
)


@given(
    phases=st.one_of(st.just(DEFAULT_PHASES), step_down_phases()),
    ladder=ladders,
    max_s=st.integers(60, 10_800),
    users=st.lists(st.booleans(), min_size=1, max_size=8),
    paused_ms=st.integers(0, 3_600_000),
    taps=st.lists(
        st.tuples(st.integers(0, 7), st.integers(0, 400_000), st.integers(-2, 2)), min_size=1, max_size=120
    ),
)
@PROPERTY
def test_random_bid_streams_keep_the_invariants(
    phases: tuple[Phase, ...],
    ladder: tuple[Santim, ...],
    max_s: int,
    users: list[bool],
    paused_ms: int,
    taps: list[tuple[int, int, int]],
) -> None:
    started = 1_800_000_000_000
    # a pause before the first bid (B07 resumes add to paused_total_ms): the clock and the stop move with it
    drop = Drop(started, phases, max_s, ladder, start_deadline(started, phases, max_s) + paused_ms)
    stop = hard_stop(started, paused_ms, max_s)
    members = {i: Member(registered) for i, registered in enumerate(users)}
    now = started + paused_ms
    drop.deadline = min(drop.deadline, stop)
    for user_index, gap, wrong_by in taps:
        user = user_index % len(users)
        now += gap
        member = members[user]
        expected = max(1, min(10, member.bids_used + 1 + wrong_by))
        before = drop.deadline
        verdict = check_drop("LIVE", now, drop.deadline, leader_is_me=drop.leader == user)
        event(f"drop: {verdict}")
        if verdict == "TOO_LATE":
            assert late_by_ms(now, drop.deadline) == now - drop.deadline >= 0
            break  # the closer takes it from here; nothing after the deadline can be accepted
        if verdict != "OK":
            assert verdict == "ALREADY_LEADING" and drop.leader == user
            continue
        slot = check_member(member.registered, member.bids_used, ladder, expected)
        event(f"member: {slot if isinstance(slot, str) else 'OK'}")
        if not isinstance(slot, BidSlot):
            if slot == "FEE_CHANGED":
                assert expected != member.bids_used + 1
            continue
        # accepted: every precondition held under the lock
        assert member.registered and drop.leader != user and now < before
        assert slot.bid_number == member.bids_used + 1 <= len(ladder)
        assert slot.fee_santim == ladder[slot.bid_number - 1]
        _, after = new_deadline(started, paused_ms, before, now, phases, max_s)
        assert before <= after <= stop  # never shorter, never past the safety stop
        drop.deadline, drop.leader = after, user
        drop.accepted.append((user, now))
        member.bids_used += 1
        member.spent += slot.fee_santim
    for member in members.values():
        assert member.bids_used <= len(ladder)
        assert member.spent <= sum(ladder)
        if not member.registered:
            assert member.bids_used == 0
    if drop.accepted:
        assert drop.leader == drop.accepted[-1][0]  # the winner is the last accepted bid
        times = [at for _, at in drop.accepted]
        assert times == sorted(times)
