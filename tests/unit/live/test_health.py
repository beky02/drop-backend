"""B30: the gateway's self-probe (`/readyz`'s `passing`, `/livez`'s `stuck`) and the loop-stall meter, on a
fake clock: no test sleeps or races a bound (B13a). The probe's own bound (`_probe`) is a guard that the
fakes, which answer at once or wait on an event, never reach."""

from __future__ import annotations

import asyncio

import pytest
from structlog.testing import capture_logs

from app.modules.live.health import SocketPathProbe, StallMeter
from tests.unit.live.fakes import FakeSource


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Tickets:
    def __init__(self) -> None:
        self.fail = False
        self.pings = 0

    async def redeem(self, ticket: str) -> None:
        return None

    async def ping(self) -> None:
        self.pings += 1
        if self.fail:
            raise ConnectionError("redis down")


class Rig:
    def __init__(self) -> None:
        self.clock = Clock()
        self.feed_up = True
        self.tickets = Tickets()
        self.source = FakeSource()
        self.probe = _probe(self)


def _probe(rig: Rig) -> SocketPathProbe:
    return SocketPathProbe(
        lambda: rig.feed_up,
        rig.tickets,
        rig.source,
        every_s=5.0,
        timeout_s=12.0,
        stuck_after_s=30.0,
        monotonic=rig.clock,
    )


def _stuck(rig: Rig) -> bool:  # a call, so mypy doesn't narrow the property between asserts
    return rig.probe.stuck


def _passing(rig: Rig) -> bool:
    return rig.probe.passing


@pytest.fixture
def rig() -> Rig:
    return Rig()


async def test_each_step_runs_and_a_pass_is_passing(rig: Rig) -> None:
    assert not _passing(rig) and not _stuck(rig)  # nothing checked yet; the window just began
    assert await rig.probe.check() is True
    assert (rig.tickets.pings, rig.source.probe_reads) == (1, 1)
    assert _passing(rig)


@pytest.mark.parametrize("step", ["feed", "tickets", "database"])
async def test_any_failed_step_fails_the_check(rig: Rig, step: str) -> None:
    assert await rig.probe.check() is True
    rig.feed_up = step != "feed"
    rig.tickets.fail = step == "tickets"
    rig.source.fail_probe = step == "database"
    assert await rig.probe.check() is False
    assert not _passing(rig) and not _stuck(rig)


async def test_stuck_only_after_the_window(rig: Rig) -> None:
    assert await rig.probe.check() is True
    rig.source.fail_probe = True
    for _ in range(6):  # 30 s of failed checks, every 5 s
        rig.clock.now += 5
        assert await rig.probe.check() is False
    assert not _stuck(rig)  # exactly 30 s since the last pass
    rig.clock.now += 0.1
    assert _stuck(rig)
    rig.source.fail_probe = False
    assert await rig.probe.check() is True
    assert _passing(rig) and not _stuck(rig)


async def test_a_blip_never_reads_as_stuck(rig: Rig) -> None:
    """A Redis or Postgres blip shorter than the window: `/readyz` says no while it lasts, `/livez` never."""
    assert await rig.probe.check() is True
    rig.tickets.fail = True
    for _ in range(5):
        rig.clock.now += 5
        assert await rig.probe.check() is False
        assert not _passing(rig) and not _stuck(rig)
    rig.tickets.fail = False
    rig.clock.now += 1
    assert await rig.probe.check() is True
    rig.clock.now += 29
    assert _passing(rig) is False  # no check for 29 s: overdue (the loop would have run)
    assert not _stuck(rig)


async def test_the_window_counts_from_the_start_until_the_first_pass(rig: Rig) -> None:
    rig.feed_up = False
    rig.clock.now += 30.5
    assert await rig.probe.check() is False
    assert _stuck(rig)


async def test_stuck_is_logged_once_when_livez_sees_it_first(rig: Rig) -> None:
    """The window can pass between two checks (or during a hung one): `/livez` logs `live_stuck`, once."""
    assert await rig.probe.check() is True
    rig.clock.now += 31
    with capture_logs() as logs:
        assert rig.probe.report_stuck() and rig.probe.report_stuck()
        rig.source.fail_probe = True
        assert await rig.probe.check() is False
    assert [e["event"] for e in logs if e["event"] == "live_stuck"] == ["live_stuck"]
    assert logs[0]["since_pass_s"] == 31.0


async def test_a_hung_check_reads_as_overdue_then_stuck(rig: Rig) -> None:
    """A check that never ends (its bound not landing): not passing once it is overdue, stuck after the
    window, though nothing reported a failure."""
    assert await rig.probe.check() is True
    rig.source.hold_probe()
    hung = asyncio.create_task(rig.probe.check())
    await asyncio.sleep(0)
    rig.clock.now += 5 + 12
    assert _passing(rig)  # within one interval and one bound of the last pass
    rig.clock.now += 0.1
    assert not _passing(rig) and not _stuck(rig)
    rig.clock.now += 13
    assert _stuck(rig)
    rig.source.release_probe()
    assert await hung is True


async def test_probe_failure_log_names_the_step_only(rig: Rig) -> None:
    """Rule 11: the step, how long it has failed and the error's type; never a message (a DSN, a ticket)."""
    rig.source.fail_probe = True
    with capture_logs() as logs:
        assert await rig.probe.check() is False
        rig.clock.now += 31
        assert await rig.probe.check() is False
        rig.source.fail_probe = False
        assert await rig.probe.check() is True
    failed = [e for e in logs if e["event"] == "live_probe_failed"]
    assert [e["step"] for e in failed] == ["database", "database"]
    assert failed[1]["failing_for_s"] == 31.0 and failed[0]["exc_type"] == "ConnectionError"
    assert [e["failures"] for e in failed] == [1, 1]
    assert all("db down" not in repr(e) for e in logs)
    assert [e["event"] for e in logs if e["event"] in ("live_stuck", "live_probe_recovered")] == [
        "live_stuck",
        "live_probe_recovered",
    ]


async def test_probe_failures_are_logged_once_per_interval(rig: Rig) -> None:
    """A failing check every second during an outage: one line at once, then one per 10 s with the count
    (concurrency MINOR 5)."""
    rig.tickets.fail = True
    with capture_logs() as logs:
        for _ in range(21):
            assert await rig.probe.check() is False
            rig.clock.now += 1
    failed = [e for e in logs if e["event"] == "live_probe_failed"]
    assert [(e["failing_for_s"], e["failures"]) for e in failed] == [(0.0, 1), (10.0, 10), (20.0, 10)]


def test_loop_stalls_are_logged_once_per_interval() -> None:
    meter = StallMeter(0.0, every_s=0.5, stall_ms=1000, report_s=10)
    assert meter.tick(0.5) is None  # on time
    assert meter.tick(1.25) is None  # 0.25 s late: not a stall
    assert meter.tick(3.25) is None  # 1.5 s late: a stall, reported with the window
    assert meter.tick(6.75) is None  # 3 s late: the worst
    assert meter.tick(7.25) is None
    assert meter.tick(10.5) == {"stalls": 3, "max_ms": 3000, "window_s": 10.5}  # 2.75 s late, then due
    assert meter.tick(11.0) is None  # counts start again
    assert meter.tick(30.0) == {"stalls": 1, "max_ms": 18500, "window_s": 19.5}
    assert meter.tick(30.5) is None
