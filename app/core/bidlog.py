"""Each bid's clock in the bid log (B38, contract 0.13.47): `PublicBid.resetS` and `PublicBid.clockLeftMs`.

Worked out at read time from values the server stored when it set them, never from a model of the clock. Only
three writers move `drops.deadline_at`, and each one stores the value it set:
- the engine's start (`lifecycle.start_drop`): the `deadlineAt` of its ENGINE `drop.started` audit row
  (`started_at` + the first reset, so a late start is counted);
- a bid (`bids.service`): its own `bids.deadline_after`;
- a resume (`lifecycle._resume`): the `deadlineAt` of its `drop.resumed` audit row, whose `lastSeq` (since B21f,
  29 Nov 2026) is how many bids came before it. A pause doesn't move the deadline.

So the deadline in force when bid `seq` was accepted is the deadline of a resume with `lastSeq = seq - 1` (the
largest: a resume never shortens the clock, so it is the last one's), else bid `seq - 1`'s `deadline_after`, else
for bid 1 the start's. No pause arithmetic: a resume's deadline already counts its pause.

A value that can't be exact is None, never a guess (plan §1): resume rows without a readable `lastSeq` (written
before B21f; matching them by time isn't exact), a missing start row or previous bid, a negative result. All times
are integer epoch milliseconds; pure, no I/O.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Final, NamedTuple

from app.core.clock import MS_PER_S, to_ms
from app.core.money import require_int

_SEQ: Final = re.compile(r"[0-9]+")  # a `lastSeq` as JSON writes it: ASCII digits, no sign


class ResumeMark(NamedTuple):
    """One resume, as its `drop.resumed` audit row records it."""

    after_seq: int  # its `lastSeq`: the bids before it (0: a resume before the first bid)
    deadline_ms: int  # its `deadlineAt`: the deadline it set


def _time_ms(value: str | None) -> int | None:
    """An `iso_ms` time read back, or None when it isn't one (missing, not a time, naive)."""
    if value is None:
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    if at.tzinfo is None:
        return None
    return to_ms(at)


def read_resumes(rows: Iterable[tuple[str | None, str | None]]) -> tuple[ResumeMark, ...] | None:
    """A drop's resumes from its `drop.resumed` audit rows' `(lastSeq, deadlineAt)` as text, or None when any
    one can't be read: a row from before B21f (no `lastSeq`), a malformed one. Then no bid's place relative to
    that resume is known, and every `clock_left_ms` of the drop is None."""
    marks: list[ResumeMark] = []
    for last_seq, deadline_at in rows:
        deadline_ms = _time_ms(deadline_at)
        if last_seq is None or not _SEQ.fullmatch(last_seq) or deadline_ms is None:
            return None
        try:
            after_seq = int(last_seq)
        except ValueError:  # past 4,300 digits
            return None
        marks.append(ResumeMark(after_seq, deadline_ms))
    return tuple(marks)


def read_start_deadline(deadlines: Sequence[str | None]) -> int | None:
    """The first deadline from the drop's ENGINE `drop.started` rows' `deadlineAt`: exactly one readable row, or
    None (no row: a test's stand-in start or a dev seed; two rows: a drop starts once, so a broken record)."""
    if len(deadlines) != 1:
        return None
    return _time_ms(deadlines[0])


def reset_s(accepted_ms: int, deadline_after_ms: int) -> int | None:
    """`resetS`: the clock right after the bid, in whole seconds rounded up. It is the phase's reset whenever
    the reset set the deadline (`core.clock.new_deadline`: `max(current, now + reset)`). None for a deadline
    that isn't after the bid, which the bid path never writes (every reset is at least 1 s)."""
    left = require_int(deadline_after_ms, "deadline_after_ms") - require_int(accepted_ms, "accepted_ms")
    if left <= 0:
        return None
    return -(-left // MS_PER_S)


def clock_left_ms(
    *,
    seq: int,
    accepted_ms: int,
    prev_deadline_ms: int | None,
    resumes: Sequence[ResumeMark] | None,
) -> int | None:
    """`clockLeftMs`: the time left on the deadline in force when bid `seq` was accepted at `accepted_ms`.

    `prev_deadline_ms`: bid `seq - 1`'s `deadline_after`, or for bid 1 the start's deadline (`read_start_deadline`);
    None when it isn't there. `resumes`: `read_resumes`' (None: unreadable). None when it can't be exact: unreadable
    resumes, no resume in the gap and no previous deadline, or a negative result (records that disagree: the bid
    path refuses a bid at or after its deadline)."""
    if require_int(seq, "seq") < 1:
        raise ValueError("seq must be >= 1")
    require_int(accepted_ms, "accepted_ms")
    if resumes is None:
        return None
    in_gap = [r.deadline_ms for r in resumes if r.after_seq == seq - 1]
    if in_gap:
        in_force = max(in_gap)
    elif prev_deadline_ms is None:
        return None
    else:
        in_force = require_int(prev_deadline_ms, "prev_deadline_ms")
    left = in_force - accepted_ms
    return left if left >= 0 else None
