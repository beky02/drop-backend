"""`core.live`: what a live snapshot shows of a drop's clock, per status (B08 plan D9)."""

from __future__ import annotations

import pytest

from app.core.clock import DEFAULT_PHASES, MS_PER_S, Phase, next_phase_at
from app.core.live import (
    LOBBY_STATUSES,
    NO_CLOCK,
    SNAPSHOT_STATUSES,
    LobbyClock,
    SnapshotClock,
    lobby_clock,
    public_status,
    snapshot_clock,
)
from tests.golden._golden import rows

P = DEFAULT_PHASES
T0 = 1_764_608_400_000  # 2025-12-01T17:00:00Z
MIN = 60 * MS_PER_S


def clock(status: str, **kw: int | None) -> SnapshotClock:
    args: dict[str, int | None] = {
        "started_at": T0,
        "deadline_at": T0 + 5 * MIN,
        "paused_at": None,
        "paused_total_ms": 0,
        "closed_at": None,
        "now": T0 + MIN,
    }
    args.update(kw)
    return snapshot_clock(
        status,
        started_at=args["started_at"],
        deadline_at=args["deadline_at"],
        paused_at=args["paused_at"],
        paused_total_ms=int(args["paused_total_ms"] or 0),
        closed_at=args["closed_at"],
        now=int(args["now"] or 0),
        phases=P,
    )


# ------------------------------------------------------------------ statuses
@pytest.mark.parametrize("status", SNAPSHOT_STATUSES)
def test_snapshot_statuses_show_as_themselves(status: str) -> None:
    assert public_status(status) == status


@pytest.mark.parametrize("status", ["FULFILLED", "FORFEITED"])
def test_prize_statuses_show_as_awarded(status: str) -> None:
    """B10's claim outcomes are not the auction's: the live room shows the drop was won."""
    assert public_status(status) == "AWARDED"


@pytest.mark.parametrize("status", ["DRAFT", "BOGUS", "live", ""])
def test_draft_and_unknown_statuses_are_refused(status: str) -> None:
    with pytest.raises(ValueError, match="no live view"):
        public_status(status)


def test_snapshot_statuses_are_the_schema_enum(ws_schema: dict[str, object]) -> None:
    defs = ws_schema["$defs"]
    assert isinstance(defs, dict)
    assert tuple(defs["snapshot"]["properties"]["status"]["enum"]) == SNAPSHOT_STATUSES


# ------------------------------------------------------------------ no clock
@pytest.mark.parametrize("status", ["SCHEDULED", "POSTPONED", "CANCELLED"])
def test_no_running_clock(status: str) -> None:
    """A CANCELLED drop that was LIVE still has its times stored: none of them is shown."""
    assert clock(status) == NO_CLOCK
    assert clock(status, started_at=None, deadline_at=None) == NO_CLOCK
    assert SnapshotClock(None, None, None, None, None) == NO_CLOCK


# ------------------------------------------------------------------ LIVE
def test_live_at_now() -> None:
    got = clock("LIVE", now=T0 + MIN)
    assert got == SnapshotClock(
        deadline_at=T0 + 5 * MIN, paused_at=None, phase_index=0, reset_s=300, next_phase_at=T0 + 20 * MIN
    )


def test_live_past_completed_pauses() -> None:
    """Live time excludes completed pauses: 25 min on the wall clock with 6 min paused is still the first
    phase (19 min of live time), and the next one starts 6 min later than without the pause."""
    got = clock("LIVE", now=T0 + 25 * MIN, paused_total_ms=6 * MIN, deadline_at=T0 + 26 * MIN)
    assert (got.phase_index, got.reset_s) == (0, 300)
    assert got.next_phase_at == T0 + 6 * MIN + 20 * MIN


def test_live_in_the_final_phase_shows_last_call_next() -> None:
    got = clock("LIVE", now=T0 + 50 * MIN, deadline_at=T0 + 50 * MIN + 10_000)
    assert (got.phase_index, got.reset_s, got.next_phase_at) == (3, 30, T0 + 60 * MIN)  # B26a: Last call


def test_live_in_the_last_phase_has_no_next_phase() -> None:
    got = clock("LIVE", now=T0 + 70 * MIN, deadline_at=T0 + 70 * MIN + 5_000)
    assert (got.phase_index, got.reset_s, got.next_phase_at) == (4, 10, None)


def test_live_past_its_deadline_still_shows_it() -> None:
    """The closer is about to close it: the client shows 0:00 and waits for `closed`."""
    got = clock("LIVE", now=T0 + 6 * MIN, deadline_at=T0 + 5 * MIN)
    assert got.deadline_at == T0 + 5 * MIN


@pytest.mark.parametrize("missing", ["started_at", "deadline_at"])
def test_live_needs_its_times(missing: str) -> None:
    with pytest.raises(ValueError, match="started_at and deadline_at"):
        clock("LIVE", **{missing: None})


# ------------------------------------------------------------------ PAUSED
def test_paused_is_frozen_at_paused_at() -> None:
    """The core.clock rule: while PAUSED, `now = paused_at`. Time left = deadline - pausedAt."""
    paused = T0 + 19 * MIN
    frozen = clock("PAUSED", paused_at=paused, deadline_at=T0 + 21 * MIN, now=paused + 1)
    assert frozen == SnapshotClock(
        deadline_at=T0 + 21 * MIN, paused_at=paused, phase_index=0, reset_s=300, next_phase_at=T0 + 20 * MIN
    )
    for later in (paused + MIN, paused + 3 * 3600 * MS_PER_S):  # however long the pause lasts
        assert clock("PAUSED", paused_at=paused, deadline_at=T0 + 21 * MIN, now=later) == frozen
    assert frozen.next_phase_at is not None and frozen.deadline_at is not None
    assert frozen.next_phase_at - paused == MIN  # time to the next phase, as at the pause
    assert frozen.deadline_at - paused == 2 * MIN  # time left, as at the pause


def test_paused_needs_paused_at() -> None:
    with pytest.raises(ValueError, match="paused_at"):
        clock("PAUSED", paused_at=None)


# ------------------------------------------------------------------ finished
@pytest.mark.parametrize("status", ["AWARDED", "NO_WINNER", "CLOSED", "FULFILLED", "FORFEITED"])
def test_finished_is_frozen_at_the_close(status: str) -> None:
    closed = T0 + 22 * MIN
    got = clock(status, closed_at=closed, deadline_at=closed, now=closed + 3600 * MS_PER_S)
    assert got == SnapshotClock(
        deadline_at=closed, paused_at=None, phase_index=1, reset_s=180, next_phase_at=None
    )


def test_finished_without_closed_at_uses_the_deadline() -> None:
    """B07 always sets `closed_at = deadline_at`; a row without it still shows its last deadline."""
    got = clock("AWARDED", closed_at=None, deadline_at=T0 + 4 * MIN, now=T0 + 9 * MIN)
    assert (got.deadline_at, got.phase_index, got.next_phase_at) == (T0 + 4 * MIN, 0, None)


# ------------------------------------------------------------------ golden rows through the view
@pytest.mark.parametrize("row", rows("phase_cases.csv"), ids=lambda r: r["elapsed_ms"])
def test_golden_phase_rows_through_the_view(row: dict[str, str]) -> None:
    elapsed = int(row["elapsed_ms"])
    live = clock("LIVE", now=T0 + elapsed, deadline_at=T0 + elapsed + MIN)
    assert (live.phase_index, live.reset_s) == (
        int(row["expected_phase_index"]),
        int(row["expected_reset_s"]),
    )
    paused = clock(
        "PAUSED", paused_at=T0 + elapsed, deadline_at=T0 + elapsed + MIN, now=T0 + elapsed + 7 * MIN
    )
    assert (paused.phase_index, paused.reset_s) == (live.phase_index, live.reset_s)


def test_golden_paused_shifts_phase_row_through_the_view() -> None:
    """`clock_cases.csv: paused_shifts_phase`: 5 min paused, wall 23:20 → live 18:20, still phase 1 (5:00)."""
    (row,) = [r for r in rows("clock_cases.csv") if r["case"] == "paused_shifts_phase"]
    start, total, now = int(row["started_at_ms"]), int(row["paused_total_ms"]), int(row["now_ms"])
    got = snapshot_clock(
        "LIVE",
        started_at=start,
        deadline_at=int(row["current_deadline_ms"]),
        paused_at=None,
        paused_total_ms=total,
        closed_at=None,
        now=now,
        phases=P,
    )
    assert got.reset_s == int(row["expected_reset_s"])
    assert got.next_phase_at == next_phase_at(start, total, now, P)


def test_custom_phases() -> None:
    phases = (Phase(0, 60), Phase(30, 40))
    got = snapshot_clock(
        "LIVE",
        started_at=T0,
        deadline_at=T0 + 60_000,
        paused_at=None,
        paused_total_ms=0,
        closed_at=None,
        now=T0 + 10_000,
        phases=phases,
    )
    assert got == SnapshotClock(T0 + 60_000, None, 0, 60, T0 + 30_000)


def test_next_phase_past_three_hours_is_shown() -> None:
    # B26a (ADR-020): no safety stop hides a later phase from `nextPhaseAt`
    phases = (Phase(0, 300), Phase(14_400, 60))
    got = snapshot_clock(
        "LIVE",
        started_at=T0,
        deadline_at=T0 + 10_900_000,
        paused_at=None,
        paused_total_ms=0,
        closed_at=None,
        now=T0 + 10_800_000,
        phases=phases,
    )
    assert got == SnapshotClock(T0 + 10_900_000, None, 0, 300, T0 + 14_400_000)


# ------------------------------------------------------------------ the lobby (B21a)
def lobby(status: str, **kw: int | None) -> LobbyClock | None:
    args: dict[str, int | None] = {
        "started_at": T0,
        "deadline_at": T0 + 5 * MIN,
        "paused_at": None,
        "paused_total_ms": 0,
        "now": T0 + MIN,
    }
    args.update(kw)
    return lobby_clock(
        status,
        started_at=args["started_at"],
        deadline_at=args["deadline_at"],
        paused_at=args["paused_at"],
        paused_total_ms=int(args["paused_total_ms"] or 0),
        now=int(args["now"] or 0),
        phases=P,
    )


def test_lobby_statuses_are_the_schema_enum(ws_schema: dict[str, object]) -> None:
    defs = ws_schema["$defs"]
    assert isinstance(defs, dict)
    assert tuple(defs["lobbyFields"]["properties"]["status"]["enum"]) == LOBBY_STATUSES


@pytest.mark.parametrize("status", [s for s in SNAPSHOT_STATUSES if s not in ("LIVE", "PAUSED")])
def test_lobby_clock_only_for_live_and_paused(status: str) -> None:
    assert lobby(status) is None
    assert lobby("DRAFT") is None and lobby("FULFILLED") is None


def test_lobby_clock_live_ticks_at_the_next_phase() -> None:
    got = lobby("LIVE", now=T0 + 19 * MIN, deadline_at=T0 + 22 * MIN)
    assert got == LobbyClock(
        deadline_at=T0 + 22 * MIN,
        paused_at=None,
        phase_index=0,
        reset_s=300,
        next_phase_at=T0 + 20 * MIN,
        join_open=True,
        changes_at=T0 + 20 * MIN,
    )


def test_lobby_clock_live_ticks_at_0_00_before_the_next_phase() -> None:
    got = lobby("LIVE", now=T0 + MIN, deadline_at=T0 + 5 * MIN)
    assert got is not None and (got.join_open, got.changes_at) == (True, T0 + 5 * MIN)


def test_lobby_clock_in_the_last_phase_ticks_at_0_00() -> None:
    got = lobby("LIVE", now=T0 + 70 * MIN, deadline_at=T0 + 70 * MIN + 5_000)
    assert got is not None
    assert (got.phase_index, got.reset_s, got.next_phase_at) == (4, 10, None)
    assert got.changes_at == T0 + 70 * MIN + 5_000


@pytest.mark.parametrize("past", [0, 1, MIN])
def test_lobby_clock_closed_to_joins_at_and_past_0_00(past: int) -> None:
    """At 0:00 the join is closed (B20a, O31) and nothing more changes on its own: `closed` follows."""
    got = lobby("LIVE", now=T0 + 5 * MIN + past, deadline_at=T0 + 5 * MIN)
    assert got is not None and (got.join_open, got.changes_at) == (False, None)
    assert got.deadline_at == T0 + 5 * MIN


def test_lobby_clock_paused_is_frozen_and_closed_to_joins() -> None:
    paused = T0 + 19 * MIN
    frozen = lobby("PAUSED", paused_at=paused, deadline_at=T0 + 21 * MIN, now=paused + 1)
    assert frozen == LobbyClock(
        deadline_at=T0 + 21 * MIN,
        paused_at=paused,
        phase_index=0,
        reset_s=300,
        next_phase_at=T0 + 20 * MIN,
        join_open=False,
        changes_at=None,
    )
    assert (
        lobby("PAUSED", paused_at=paused, deadline_at=T0 + 21 * MIN, now=paused + 3 * 3600 * MS_PER_S)
        == frozen
    )


def test_lobby_clock_counts_live_time_only() -> None:
    got = lobby("LIVE", now=T0 + 25 * MIN, paused_total_ms=6 * MIN, deadline_at=T0 + 26 * MIN)
    assert got is not None and (got.phase_index, got.next_phase_at) == (0, T0 + 26 * MIN)
    assert got.changes_at == T0 + 26 * MIN  # the next phase and 0:00 at the same moment


@pytest.mark.parametrize("missing", ["started_at", "deadline_at"])
def test_lobby_clock_needs_its_times(missing: str) -> None:
    with pytest.raises(ValueError, match="started_at and deadline_at"):
        lobby("LIVE", **{missing: None})


def test_lobby_clock_paused_needs_paused_at() -> None:
    with pytest.raises(ValueError, match="paused_at"):
        lobby("PAUSED", paused_at=None)
