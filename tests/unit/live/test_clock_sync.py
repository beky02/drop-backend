"""`live.clock_sync.DbClock` (B08 plan D8): `serverTime` follows the database clock; the lowest round
trip wins."""

from __future__ import annotations

import asyncio

import pytest

from app.modules.live.clock_sync import DbClock, run_clock_sync


class Wall:
    def __init__(self, ms: float) -> None:
        self.ms = ms

    def __call__(self) -> float:
        return self.ms


def test_wall_clock_until_the_first_sample() -> None:
    wall = Wall(1_764_608_400_000)
    clock = DbClock(wall, mono=wall)
    assert clock.offset_ms == 0 and clock.rtt_ms is None
    assert clock.now_ms() == 1_764_608_400_000
    assert clock.server_time() == "2025-12-01T17:00:00.000Z"


def test_offset_from_the_midpoint() -> None:
    wall = Wall(1_000_000)
    clock = DbClock(wall, mono=wall)
    clock.add_sample(sent_ms=1_000_000, db_ms=1_000_260, received_ms=1_000_020)  # DB 250 ms ahead, rtt 20
    assert (clock.offset_ms, clock.rtt_ms) == (250, 20)
    assert clock.now_ms() == 1_000_250


def test_lowest_round_trip_wins_among_the_last_six() -> None:
    w = Wall(0)
    clock = DbClock(w, mono=w)
    clock.add_sample(0, 1_100, 200)  # rtt 200: offset 1000
    clock.add_sample(0, 505, 10)  # rtt 10: offset 500 (best)
    clock.add_sample(0, 900, 100)  # rtt 100: offset 850
    assert clock.offset_ms == 500
    for _ in range(6):  # the best one ages out after six newer samples
        clock.add_sample(0, 900, 100)
    assert clock.offset_ms == 850


def test_a_negative_round_trip_is_ignored() -> None:
    w = Wall(0)
    clock = DbClock(w, mono=w)
    clock.add_sample(100, 5_000, 50)
    assert clock.rtt_ms is None


async def test_sample_times_the_read() -> None:
    wall = Wall(10_000)

    async def read() -> int:
        wall.ms += 4  # the read takes 4 ms; the DB is 1 s behind
        return 9_002

    clock = DbClock(wall, mono=wall)
    await clock.sample(read)
    assert (clock.rtt_ms, clock.offset_ms) == (4, -1000)


async def test_run_clock_sync_keeps_going_after_a_failed_read(caplog: pytest.LogCaptureFixture) -> None:
    calls = 0
    stop = asyncio.Event()

    async def read() -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("db down")
        if calls == 3:
            stop.set()
        return 5

    async def sample(c: DbClock) -> None:
        await c.sample(read)

    w = Wall(0)
    clock = DbClock(w, mono=w)
    await asyncio.wait_for(run_clock_sync(clock, sample, stop, every_s=0.01), timeout=2)
    assert calls == 3 and clock.rtt_ms == 0


def test_a_wall_clock_step_does_not_move_server_time() -> None:
    """The estimate rides the monotonic clock: once sampled, a wall-clock jump changes nothing."""
    wall, mono = Wall(1_000_000), Wall(50_000)
    clock = DbClock(wall, mono=mono)
    clock.add_sample(sent_ms=50_000, db_ms=1_000_010, received_ms=50_020)  # DB = monotonic + 950,000
    assert clock.now_ms() == 1_000_000
    wall.ms += 3_600_000  # NTP steps the host an hour
    assert clock.now_ms() == 1_000_000
    mono.ms += 1_000
    assert clock.now_ms() == 1_001_000
