"""B12 criterion 2: every chaos scenario ends with zero invariant violations (plan §4.2, D10).

Each runs the processes as at launch (2 API, 2 gateways, an engine leader and a standby), 2,000 viewers and 50
bids/s on one drop for 40 s, and puts its fault in 10 s after the bidding began. Every run then checks (plan
§4.4, `Run.check`): no invariant violation of any severity (which covers `closed_at = deadline_at` and the
winner being the last bid), every acknowledged bid in the log once, every answer matching what was stored for
its key, no 5xx but 503 with `Retry-After` (and a 500 only for a COMMIT lost on the way, retried with its
key), every request answered, no process dead that the test didn't kill, no unhandled exception, every
viewer ended with every bid and the close, and a clean PII scan. The time bounds are D10's, each checked
only once the run shows the fault really came first (its precondition).

`make chaos` runs this file; the numbers go to `build/chaos_<scenario>.json`. C3 runs last: it fails its own
database over, nobody else's.
"""

from __future__ import annotations

import asyncio
import signal
import time
import uuid
from datetime import datetime, timedelta
from typing import Any

import pytest
from redis.asyncio import Redis

from tests._bidders import live_drop
from tests._perf import report
from tests._stack import Proc
from tests.chaos._faults import PostgresPair, Switch, leader
from tests.load._scenario import Rig, Run, Scenario, run_scenario

pytestmark = [pytest.mark.slow, pytest.mark.chaos]

BASE: dict[str, Any] = {
    "sockets": 2000,
    "rate": 50.0,
    "seconds": 40.0,
    "socket_clients": 4,
    "bid_clients": 2,
    "reset_s": 30,
    "settle_s": 20,
}
FAULT_AT_S = 10.0
CLOSED_REACHES_VIEWERS_S = 10.0  # D10: after Redis or the other gateway is back


async def _quiet_drop(run: Run, *, due_in_s: float) -> uuid.UUID:
    """A LIVE drop nobody bids in, due `due_in_s` from now on the DB clock: its close falls in the fault."""
    drop = await live_drop(
        run.rig.app, deadline_in=timedelta(seconds=due_in_s), started_ago=timedelta(seconds=5)
    )
    run.drops.append(drop)
    return drop


async def _done(run: Run, name: str) -> dict[str, Any]:
    problems = await run.check()  # first: what it counts goes into the report too
    report(name, run.figures)
    print(f"\n{name}: {run.notes} {run.figures['bids']['outcomes']} {run.figures['sockets']}")  # noqa: T201
    assert not problems, problems
    return run.figures


def _acquired_at(proc: Proc) -> float:
    """Host time (s) of the engine's last `engine_leader_acquired` line."""
    stamps = [str(ln["timestamp"]) for ln in proc.lines() if ln.get("event") == "engine_leader_acquired"]
    assert stamps, f"{proc.name} never led"
    return datetime.fromisoformat(stamps[-1].replace("Z", "+00:00")).timestamp()


def _closed_reached_viewers_after(run: Run, since: float) -> tuple[float, int, int]:
    """How long after `since` (host s) the last viewer of the quiet drop saw its close (the `closed` event,
    or a snapshot in a final status once it reconnected), how many viewers it had and how many missed it.
    No assertion here: the caller runs `Run.check` and writes the report first."""
    drop = str(run.quiet_drops[0])
    ends = [v["end_ms"] for v in run.viewers if v["drop"] == drop]
    seen = [float(e) for e in ends if e is not None]
    late = max(seen) / 1000 - since if seen else float("inf")
    return late, len(ends), len(ends) - len(seen)


async def test_c1_engine_leader_killed(rig: Rig) -> None:
    """SIGKILL the engine leader with a drop overdue, as when it dies right before a deadline: the standby
    leads within about a second, closes the drop with `closed_at = deadline_at` at most 3 s after its
    deadline, and the relay goes on.

    The standby is paused (SIGSTOP) for the milliseconds the kill and the overdue drop take, so it can't lead
    before the drop is overdue: its close is the new leader's sweep of work that fell due while no leader ran
    (B12 concurrency review L1)."""
    quiet: list[uuid.UUID] = []
    times: dict[str, float] = {}

    async def fault(run: Run) -> None:
        await asyncio.sleep(FAULT_AT_S)
        victim = leader(run)
        standby = next(p for p in run.engines if p is not victim)
        standby.signal(signal.SIGSTOP)
        try:
            victim.kill()
            times["killed"] = time.time()
            quiet.append(await _quiet_drop(run, due_in_s=-0.5))  # overdue, and nobody leads to close it
            times["overdue"] = time.time()
        finally:
            standby.signal(signal.SIGCONT)
        await asyncio.sleep(3)
        times["acquired"] = _acquired_at(leader(run))
        run.notes.append(
            f"killed {victim.name} at {times['killed'] - run.started_at:.1f} s with a drop overdue; "
            f"{standby.name} led {times['acquired'] - times['killed']:.2f} s later"
        )

    run = await run_scenario(rig, Scenario("c1", **BASE), fault=fault)
    figures = await _done(run, "chaos_c1")
    due = figures["drops"][str(quiet[0])]
    assert due["status"] == "NO_WINNER", due
    assert times["acquired"] > times["overdue"], times  # the precondition: overdue before anyone led
    assert times["acquired"] - times["killed"] <= 2.0, times  # D10: the standby leads within about a second
    assert due["drift_ms"] is not None and due["drift_ms"] <= 3000, due  # D10: closed at most 3 s late


async def test_c2_gateway_killed(rig: Rig) -> None:
    """SIGKILL one of the two gateways (about 1,000 sockets): its viewers get new tickets and reconnect to the
    other with backoff, as the mini-app does; every viewer converges; no 5xx on tickets. A quiet drop falls
    due 2 s after the kill: on time in the DB, and its close reaches every one of its viewers within 10 s
    (D10, B12 concurrency review L2)."""
    times: dict[str, float] = {}

    async def fault(run: Run) -> None:
        await asyncio.sleep(FAULT_AT_S)
        run.gateways[0].kill()
        times["killed"] = time.time()
        times["due"] = await run.due_in(run.quiet_drops[0], 2.0)
        run.notes.append(f"killed {run.gateways[0].name}; the quiet drop due 2 s later")

    run = await run_scenario(rig, Scenario("c2", **BASE, quiet=1), fault=fault)
    late, viewers, missed = _closed_reached_viewers_after(run, max(times["due"], times["killed"]))
    run.notes.append(f"the quiet drop's last viewer saw its close {late:.2f} s after its deadline")
    figures = await _done(run, "chaos_c2")
    errors = figures["sockets"]["errors"]
    assert not [k for k in errors if k.startswith("ticket_5")], errors
    assert figures["sockets"]["reconnects"] >= 1, "nobody was on the killed gateway"
    for drop in figures["drops"].values():
        assert drop["drift_ms"] is not None and drop["drift_ms"] <= 1000, drop  # on time in the DB
    assert viewers and not missed, f"{missed} of the quiet drop's {viewers} viewers missed its close"
    assert late <= CLOSED_REACHES_VIEWERS_S, f"the last viewer saw the close {late:.1f} s after it"


async def test_c4_redis_restart(rig: Rig, redis_switch: Switch, redis_direct: str) -> None:
    """Redis gone for 15 s (past the gateways' 2 s grace), then back empty, as a restart without persistence
    leaves it: bids go on (in-memory limits), events wait in the outbox, the close is on time in the DB, the
    gateways close their sockets with 1013 and the viewers come back once tickets work; the backlog is
    sent. A quiet drop closes during the outage, and its close reaches every one of its viewers within 10 s
    after Redis is back (D10)."""
    window: dict[str, float] = {}

    async def fault(run: Run) -> None:
        await asyncio.sleep(FAULT_AT_S)
        window["down"] = time.time() - run.started_at
        redis_switch.cut()
        window["due"] = await run.due_in(run.quiet_drops[0], 2.0)  # its close falls in the outage
        await asyncio.sleep(15)
        redis = Redis.from_url(redis_direct)
        await redis.flushall()  # what a restart leaves: no tickets, no limit windows, no subscriptions
        await redis.aclose()
        redis_switch.restore()
        window["up"] = time.time() - run.started_at
        run.notes.append(f"Redis down {window['down']:.1f}-{window['up']:.1f} s")

    run = await run_scenario(rig, Scenario("c4", **BASE, quiet=1), fault=fault)
    up = run.started_at + window["up"]
    late, viewers, missed = _closed_reached_viewers_after(run, up)
    run.notes.append(f"the quiet drop's last viewer saw its close {late:.2f} s after Redis was back")
    figures = await _done(run, "chaos_c4")
    during = [b for b in run.bids if window["down"] + 1 <= b["t"] <= window["up"] - 1]
    assert any(b["status"] == 201 for b in during), "no bid was accepted while Redis was down"
    assert figures["sockets"]["unexpected_closes"].get("1013", 0) >= 1, figures["sockets"]
    for drop in figures["drops"].values():
        assert drop["drift_ms"] is not None and drop["drift_ms"] <= 1000, drop
    assert window["due"] < up, window  # the precondition: the quiet drop closed while Redis was down
    assert viewers and not missed, f"{missed} of the quiet drop's {viewers} viewers missed its close"
    assert late <= CLOSED_REACHES_VIEWERS_S, (
        f"the last viewer saw the close {late:.1f} s after Redis came back"
    )


async def test_c5_redis_pubsub_cut(rig: Rig, redis_direct: str) -> None:
    """Redis cuts the gateways' subscriptions while one gateway is stalled (SIGSTOP for 10 s, then SIGCONT):
    each finds its feed gone, resyncs every socket, and no gap stays (B08 D33, now under the whole stack).

    In production the cut comes from `client-output-buffer-limit pubsub` when a gateway stops reading. Here
    Docker Desktop's port forwarding keeps reading for the stalled gateway and buffers, so Redis never sees a
    slow reader and the limit can't trip (tried at 150 bids/s, 32 kB, 10 s): the test lowers it all the same,
    and then closes the subscriptions itself (`CLIENT KILL TYPE pubsub`), which is what a tripped limit does.
    The gateways reach Redis directly (no switch); the stop stays under the 20 s WebSocket ping."""
    redis = Redis.from_url(redis_direct)
    before = await redis.config_get("client-output-buffer-limit")
    await redis.config_set("client-output-buffer-limit", "pubsub 32kb 16kb 1")
    killed: list[int] = []

    async def fault(run: Run) -> None:
        await asyncio.sleep(FAULT_AT_S)
        gateway = run.gateways[0]
        gateway.signal(signal.SIGSTOP)
        await asyncio.sleep(5)
        killed.append(int(await redis.execute_command("CLIENT", "KILL", "TYPE", "pubsub")))
        await asyncio.sleep(5)
        gateway.signal(signal.SIGCONT)
        run.notes.append(f"stopped {gateway.name} for 10 s; Redis cut {killed[0]} subscriptions at 5 s")

    scenario = Scenario("c5", **BASE, gateway_env={"REDIS_URL": redis_direct})
    try:
        run = await run_scenario(rig, scenario, fault=fault)
    finally:
        await redis.config_set("client-output-buffer-limit", before["client-output-buffer-limit"])
        await redis.aclose()
    await _done(run, "chaos_c5")
    assert killed and killed[0] >= 2, killed  # both gateways' subscriptions
    for gateway in run.gateways:
        events = [str(line.get("event")) for line in gateway.lines()]
        assert "live_feed_down" in events or "live_feed_error" in events, (gateway.name, sorted(set(events)))
        assert events.count("live_feed_up") >= 2, (gateway.name, events.count("live_feed_up"))  # it came back


async def test_c3_postgres_failover(pair_rig: tuple[Rig, PostgresPair]) -> None:
    """D4 = A: the primary is killed and, after 3 s with nothing at its address, its synchronous replica is
    promoted behind the switch. While it runs the API answers 201, 409, 429 and 503 (D5), and 500 only for a
    COMMIT lost on the way (contract 0.12.2): the bidder retries those with the same key, and every answer is
    held to what was stored for it (`Run.check`). No acknowledged bid is missing on the new primary; one
    engine leads there; the gateways and the relay recover; a drop due during the outage closes within 5 s
    after the new primary takes connections."""
    rig, pg = pair_rig
    quiet: list[uuid.UUID] = []

    after: dict[str, Any] = {}

    async def fault(run: Run) -> None:
        await asyncio.sleep(FAULT_AT_S)
        quiet.append(await _quiet_drop(run, due_in_s=1.0))  # due 1 s into the 3 s outage
        await asyncio.to_thread(pg.fail_over, 3.0)
        steps = ", ".join(f"{step} {at - run.started_at:.1f} s" for step, at in pg.timeline)
        run.notes.append(steps)
        await asyncio.sleep(5)  # then: both engines still running, one of them leading on the new primary
        after["alive"] = [p.name for p in run.engines if p.alive()]
        after["leader"] = leader(run).name
        run.notes.append(f"after the failover: {after}")

    run = await run_scenario(rig, Scenario("c3", **BASE), fault=fault)
    figures = await _done(run, "chaos_c3")
    outcomes = {key.split()[0] for key in figures["bids"]["outcomes"]}
    assert outcomes <= {"201", "409", "429", "500", "503"}, figures["bids"]["outcomes"]
    restored = dict(pg.timeline)["switch restored"]
    due = figures["drops"][str(quiet[0])]
    assert due["status"] == "NO_WINNER", due
    cut = dict(pg.timeline)["switch cut"]
    assert due["deadline_host_s"] < restored, (due, pg.timeline)  # the precondition: due in the outage
    # nothing commits between the cut and the restore: a close after the cut ran on the new primary
    assert due["closed_host_s"] is not None and due["closed_host_s"] > cut, (due, pg.timeline)
    assert due["closed_host_s"] is not None and due["closed_host_s"] - restored <= 5.0, (due, pg.timeline)
    assert len(after["alive"]) == 2, after  # both engines survived the failover, one leads
