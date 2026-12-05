"""Polls, "You pick the next prize" (B34). Pure: `modules/polls` reads a poll's row and the database clock
(`now_ms`, epoch milliseconds as in `core.clock`) and its vote counts, then asks these functions.

- **Shares** (`percents`): each option's share of the votes in whole percent, adding to exactly 100 when
  there are votes (the largest remainder method), all 0 with none. Every share is its exact share rounded
  down or up; an option nobody picked shows 0, and more votes never show a smaller share. The points left
  after rounding down go to the largest remainders, ties to the larger count, then to the earlier option
  (positions are the poll's order), so the same counts always give the same shares.
- **Status** (`status_at`): a poll is DRAFT, OPEN or CLOSED (`polls.status`). An OPEN poll is closed from
  its `ends_at` on, with no job (plan D5): the public read and the vote both decide by the database clock.
  `is_current` is what `GET /polls/current` shows: an OPEN poll from its `opens_at` until before its end.
- **The vote** (`vote_refusal`, B34b plan D5): why a vote is refused, or None when it is taken (exactly when
  `is_current`). A poll players never saw is `NOT_FOUND`: a DRAFT, a DRAFT set aside without being opened
  (CLOSED with no `opened_at`), or an OPEN poll before its `opens_at`. A poll they saw end is `POLL_CLOSED`:
  closed by staff, or OPEN from its `ends_at` on.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final, Literal

from app.core.money import require_int

PollStatus = Literal["DRAFT", "OPEN", "CLOSED"]
VoteRefusal = Literal["NOT_FOUND", "POLL_CLOSED"]
STATUSES: Final[tuple[PollStatus, ...]] = ("DRAFT", "OPEN", "CLOSED")  # = migration 0026's CHECK
MIN_OPTIONS: Final = 2  # spec §5: 2–6 options
MAX_OPTIONS: Final = 6
WHOLE: Final = 100


def percents(counts: Sequence[int]) -> tuple[int, ...]:
    """Each option's share of `counts` (votes per option, in the poll's order) in whole percent: the largest
    remainder method (module docstring). Raises `ValueError` for fewer than 2 or more than 6 options or a
    negative count, `TypeError` for a count that isn't exactly `int`."""
    if not MIN_OPTIONS <= len(counts) <= MAX_OPTIONS:
        raise ValueError(f"a poll has {MIN_OPTIONS} to {MAX_OPTIONS} options, got {len(counts)}")
    for count in counts:
        require_int(count, "a vote count")
        if count < 0:
            raise ValueError("a vote count is never negative")
    total = sum(counts)
    if total == 0:
        return tuple(0 for _ in counts)
    floors = [WHOLE * c // total for c in counts]
    left = WHOLE - sum(floors)  # 0 ≤ left < len(counts): each floor loses less than one point
    # the largest remainder first (100·c mod total, all over the same total), then the larger count, then the
    # earlier option
    order = sorted(range(len(counts)), key=lambda i: (-(WHOLE * counts[i] % total), -counts[i], i))
    for i in order[:left]:
        floors[i] += 1
    return tuple(floors)


def status_at(status: PollStatus, *, ends_at_ms: int, now_ms: int) -> PollStatus:
    """The poll's status as the API shows it at `now_ms` (the database clock): an OPEN poll is CLOSED from
    `ends_at_ms` on. A DRAFT stays a DRAFT (it can't be opened past its end)."""
    if status not in STATUSES:
        raise ValueError(f"unknown poll status {status!r}")
    require_int(ends_at_ms, "ends_at_ms")
    require_int(now_ms, "now_ms")
    if status == "OPEN" and now_ms >= ends_at_ms:
        return "CLOSED"
    return status


def is_current(status: PollStatus, *, opens_at_ms: int, ends_at_ms: int, now_ms: int) -> bool:
    """`GET /polls/current` shows it (and B34b takes votes for it): OPEN and `opens_at <= now < ends_at` by
    the database clock, as `modules/polls`' read and 0026's vote guard decide."""
    require_int(opens_at_ms, "opens_at_ms")
    return status_at(status, ends_at_ms=ends_at_ms, now_ms=now_ms) == "OPEN" and opens_at_ms <= now_ms


def vote_refusal(
    status: PollStatus, *, opened: bool, opens_at_ms: int, ends_at_ms: int, now_ms: int
) -> VoteRefusal | None:
    """Why a vote in this poll is refused at `now_ms` (the database clock), or None when it is taken:
    exactly when `is_current` (module docstring). `opened`: the poll has an `opened_at` (0026 pairs it with
    the status: a DRAFT never has one, an OPEN poll always does; anything else raises `ValueError`)."""
    if type(opened) is not bool:
        raise TypeError("opened must be a bool")
    if status not in STATUSES:
        raise ValueError(f"unknown poll status {status!r}")
    if (status == "DRAFT" and opened) or (status == "OPEN" and not opened):
        raise ValueError(f"a {status} poll is never {'opened' if opened else 'unopened'}")
    require_int(opens_at_ms, "opens_at_ms")
    if not opened:
        return "NOT_FOUND"  # a DRAFT, or one set aside without being opened: players never saw it
    if status_at(status, ends_at_ms=ends_at_ms, now_ms=now_ms) == "CLOSED":
        return "POLL_CLOSED"
    if now_ms < opens_at_ms:
        return "NOT_FOUND"  # opened ahead of its time: not shown yet
    return None
