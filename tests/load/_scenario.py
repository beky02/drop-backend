"""B12: one load (or chaos) run, start to end, and what it measured.

1. Seed: SCHEDULED drops with a single phase (`reset_s`: a drop closes that long after its last bid), and
   funded, registered bidders straight in the DB with tokens signed by the test key (B06's `make_bidders`).
2. Start the processes as at launch (`tests/_stack.py`): API processes, gateways, an engine leader and a
   standby (the relay runs in the leader), the telebirr mock. Production settings, but for the knobs named.
3. Connect the viewers (`_clients.py sockets`), then read the DB clock offset, start the drops, and run the
   bidders (and the signup burst, if any) from a common start time.
4. Sample while it runs: the lock queue (`pg_stat_activity`), the audit lock's waiters (`pg_locks`, S3),
   each process's CPU and memory (`ps`).
5. When the bidders are done, wait for every drop to close and for the viewers to see it, stop them, read the
   offset again, and compute the figures (`Run.figures`).
6. The checks of plan §4.4 (`Run.check`): no invariant violation; every acknowledged bid in the log once;
   every answer matches what `bid_attempts` stored for its key (a 409 wrote no bid, a 503 stored nothing); no
   5xx but 503 with `Retry-After`, and 500s only for a COMMIT lost on the way (contract 0.12.2), each retried
   with its key; every request answered; no process died that the test didn't kill; no unhandled exception
   in any log; a clean PII scan of every log and client output.

`fault` (chaos) is an async callable the run calls once the bidding has begun, with the run itself. A
scenario's `quiet` drops have viewers and no bidders: a fault moves their deadline into itself
(`Run.due_in`), so their close falls in it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import subprocess
import sys
import time
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, fields
from datetime import timedelta
from pathlib import Path
from typing import Any, NamedTuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.modules.audit.service import AUDIT_LOCK_KEY
from app.modules.auth.interface import JwtKeys, load_jwt_keys
from app.modules.invariants.interface import check_all
from app.shared.config import Settings
from app.shared.db import db_now_ms, snapshot, tx
from tests._api import CONSENT_VERSION
from tests._bidders import make_bidders
from tests._db import DbUrls, set_test_flags
from tests._drops import insert_drop, insert_product
from tests._engine import wait_until
from tests._keys import KeySet
from tests._logscan import scan
from tests._stack import Proc, Stack
from tests.load._clients import unsure
from tests.load._measure import (
    ClockSample,
    db_offset_ms,
    fanout_latencies,
    per_second,
    percentiles,
    verdicts,
)

ROOT = Path(__file__).resolve().parents[2]
CLIENTS = [sys.executable, "-m", "tests.load._clients"]
BALANCE_SANTIM = 20_000  # ETB 200: the ladder's 10 bids (ETB 158) and room to spare, under the ETB 300 day
AUDIT_KEY_HI, AUDIT_KEY_LO = AUDIT_LOCK_KEY >> 32, AUDIT_LOCK_KEY & 0xFFFFFFFF


# plan §4.1: the environment variables `make load` takes, and the field each one sets
KNOBS: dict[str, str] = {
    "DROP_LOAD_SOCKETS": "sockets",
    "DROP_LOAD_RATE": "rate",
    "DROP_LOAD_S": "seconds",
    "DROP_LOAD_API": "apis",
    "DROP_LOAD_GATEWAYS": "gateways",
    "DROP_LOAD_DROPS": "drops",
    "DROP_LOAD_CLIENTS": "socket_clients",
    "DROP_LOAD_BID_CLIENTS": "bid_clients",
    "DROP_LOAD_SAMPLE": "sample",
    "DROP_BURST_RATE": "signup_rate",
    "DROP_BURST_S": "signup_seconds",
    "DROP_BURST_AFTER_S": "signup_after_s",
}


@dataclass(frozen=True)
class Scenario:
    name: str
    sockets: int
    rate: float  # bids per second, all drops together
    seconds: float  # of bidding
    drops: int = 1
    quiet: int = 0  # more drops with viewers and no bidders (a chaos fault sets their deadline)
    apis: int = 2
    gateways: int = 2
    engines: int = 2  # a leader and a standby
    socket_clients: int = 20
    bid_clients: int = 2
    sample: int = 500  # viewers whose every bid message is kept (exact fan-out latency)
    every: int = 10  # the fan-out latency of every 10th seq of those
    reset_s: int = 15
    entry_fee_santim: int = 0
    addresses: int = 200  # client addresses (carrier NAT: many users behind each)
    signup_rate: float = 0.0
    signup_seconds: float = 0.0
    signup_after_s: float = 0.0
    bidders_per_drop: int | None = None
    steps: tuple[tuple[float, float], ...] = ()  # (rate, seconds) one after the other on the same drops (K)
    settle_s: float = 15.0  # after the close, for the viewers to see it
    api_env: Mapping[str, str] = field(default_factory=dict)
    gateway_env: Mapping[str, str] = field(default_factory=dict)
    engine_env: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_env(cls, name: str, **defaults: Any) -> Scenario:
        """The plan's knobs (§4.1) override a default, e.g. `DROP_LOAD_SOCKETS=5000 DROP_LOAD_S=120`."""
        values = dict(defaults)
        floats = {f.name for f in fields(cls) if f.type in ("float", float)}
        for variable, name_ in KNOBS.items():
            raw = os.environ.get(variable)
            if raw is not None:
                values[name_] = float(raw) if name_ in floats else int(raw)
        return cls(name=name, **values)

    def ports_needed(self) -> int:
        """Local ports the run's client connections take at once, all from 127.0.0.1: every viewer's socket,
        the ticket and bid connections, and the processes' pools to Postgres and Redis (with headroom for the
        30 s TIME_WAIT of closed ones)."""
        tickets = 10 * self.socket_clients
        bids = 400 * self.bid_clients
        pools = 20 * self.apis + 14 * self.gateways + 12 * self.engines + 50
        return self.sockets + tickets + bids + pools + 1500

    def phases(self) -> tuple[tuple[float, float], ...]:
        return self.steps or ((self.rate, self.seconds),)

    def bidders_needed(self) -> int:
        """Each bids at most 10 times; 25 % more than the bids need, so an idle bidder is always there."""
        if self.bidders_per_drop is not None:
            return self.bidders_per_drop
        bids = sum(rate * seconds for rate, seconds in self.phases()) / self.drops
        return max(50, int(bids / 10 * 1.25) + 10)


class Stored(NamedTuple):
    """What `bid_attempts` holds for one Idempotency-Key."""

    outcome: str
    reason: str | None
    bid: str | None
    received_host_ms: float  # when the API received the request that stored it, on the host clock


@dataclass
class Rig:
    urls: DbUrls
    keys: KeySet
    redis_url: str
    work: Path
    app: AsyncEngine
    readonly: AsyncEngine
    admin: AsyncEngine  # the container's superuser: pg_stat_activity and pg_locks of every role


@dataclass
class Run:
    scenario: Scenario
    rig: Rig
    stack: Stack
    drops: list[uuid.UUID] = field(default_factory=list)
    quiet_drops: list[uuid.UUID] = field(default_factory=list)  # also in `drops`
    tokens: dict[str, list[str]] = field(default_factory=dict)
    secrets: set[str] = field(default_factory=set)  # every token handed to a client, all phases
    next_bid: dict[str, list[int]] = field(default_factory=dict)  # each bidder's next bid number, per drop
    steps: list[dict[str, Any]] = field(default_factory=list)  # per (rate, seconds) step: when it ran
    apis: list[Proc] = field(default_factory=list)
    gateways: list[Proc] = field(default_factory=list)
    engines: list[Proc] = field(default_factory=list)
    viewers: list[dict[str, Any]] = field(default_factory=list)
    bids: list[dict[str, Any]] = field(default_factory=list)
    bids_offered: int = 0
    bids_starved: int = 0
    bids_shed: int = 0  # arrivals a bid client didn't send: its `in_flight` requests were all out
    signups: list[dict[str, Any]] = field(default_factory=list)
    connected: int = 0
    offsets: list[tuple[float, float]] = field(default_factory=list)  # (offset ms, rtt ms), before and after
    started_at: float = 0.0  # host s when the bidding began
    lock_queue: list[int] = field(default_factory=list)
    audit_waits_ms: list[float] = field(default_factory=list)
    audit_waiters_max: int = 0
    cpu: dict[str, list[tuple[float, float]]] = field(default_factory=dict)  # name → [(cpu %, rss MiB)]
    load: list[float] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    died: list[str] = field(default_factory=list)  # processes gone at the end that the test didn't kill
    shutdown: list[str] = field(default_factory=list)  # processes that hung or crashed when stopped
    sample_misses: int = 0  # sampler rounds that couldn't reach the database (a failover)
    figures: dict[str, Any] = field(default_factory=dict)

    # ---------------------------------------------------------------- the steps
    async def seed(self) -> None:
        sc = self.scenario
        await set_test_flags(self.rig.urls, PAID_BIDDING_ENABLED=True)
        settings = Settings(_env_file=None, access_token_ttl_s=3600, consent_version=CONSENT_VERSION)
        async with tx(self.rig.app) as conn:
            product = await insert_product(conn)
            now = await db_now_ms(conn)
            for _ in range(sc.drops):
                drop, _ = await insert_drop(
                    conn,
                    product,
                    status="SCHEDULED",
                    start_at=now + timedelta(hours=1),
                    entry_fee_santim=sc.entry_fee_santim,
                    ladder=DEFAULT_LADDER_SANTIM,
                    phases=((0, sc.reset_s),),
                    min_registrations=1,
                )
                self.drops.append(drop)
            for _ in range(sc.quiet):
                drop, _ = await insert_drop(
                    conn,
                    product,
                    status="SCHEDULED",
                    start_at=now + timedelta(hours=1),
                    entry_fee_santim=0,
                    ladder=DEFAULT_LADDER_SANTIM,
                    phases=((0, sc.reset_s),),
                    min_registrations=0,
                )
                self.quiet_drops.append(drop)
        jwt = _jwt_keys(self.rig.keys)
        for drop in list(self.drops):
            bidders = await make_bidders(
                self.rig.app,
                jwt,
                settings,
                drop,
                sc.bidders_needed(),
                balance_santim=BALANCE_SANTIM + sc.entry_fee_santim,
                entry_fee_santim=sc.entry_fee_santim,
                prefix=f"L{len(self.tokens)}",
            )
            self.tokens[str(drop)] = [b.token for b in bidders]
            self.next_bid[str(drop)] = [1] * len(bidders)
        self.drops += self.quiet_drops

    async def start(self) -> None:
        sc = self.scenario
        for i in range(sc.apis):
            self.apis.append(self.stack.api(f"api-{i}", env=sc.api_env))
        for i in range(sc.gateways):
            self.gateways.append(self.stack.gateway(f"gateway-{i}", env=sc.gateway_env))
        for i in range(sc.engines):
            self.engines.append(self.stack.engine(f"engine-{i}", env=sc.engine_env))
        await asyncio.gather(*(self.stack.up(p) for p in (*self.apis, *self.gateways, *self.engines)))

    def _client(self, mode: str, name: str, config: dict[str, Any]) -> subprocess.Popen[bytes]:
        path = self.rig.work / f"{name}.json"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # a bid config holds tokens
        with os.fdopen(fd, "w") as config_file:
            config_file.write(json.dumps(config))
        out = os.open(self.rig.work / f"{name}.out", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        log = os.fdopen(out, "wb")
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "PYTHONPATH": str(ROOT),
        }
        proc = subprocess.Popen(  # our own interpreter and module, fixed arguments
            [*CLIENTS, mode, "--config", str(path)],
            cwd=str(self.rig.work),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        log.close()
        return proc

    def _addresses(self) -> list[str]:
        return [f"10.{20 + i // 250}.{i % 250}.{1 + i % 7}" for i in range(self.scenario.addresses)]

    async def connect_viewers(self) -> list[subprocess.Popen[bytes]]:
        sc = self.scenario
        procs = []
        per = -(-sc.sockets // sc.socket_clients) if sc.sockets else 0
        for i in range(sc.socket_clients if sc.sockets else 0):
            count = min(per, sc.sockets - i * per)
            if count <= 0:
                break
            procs.append(
                self._client(
                    "sockets",
                    f"sockets-{i}",
                    {
                        "drops": [str(d) for d in self.drops],
                        "gateways": [g.url.replace("http://", "ws://") for g in self.gateways],
                        "apis": [a.url for a in self.apis],
                        "addresses": self._addresses(),
                        "count": count,
                        "sample": max(0, min(count, sc.sample // sc.socket_clients)),
                        "seed": i,
                        "ready": str(self.rig.work / f"sockets-{i}.ready"),
                        "stop": str(self.rig.work / "stop"),
                        "out": str(self.rig.work / f"sockets-{i}.result"),
                    },
                )
            )

        def ready() -> bool:
            return all((self.rig.work / f"sockets-{i}.ready").exists() for i in range(len(procs)))

        async def all_ready() -> bool:
            for proc in procs:
                if proc.poll() is not None:
                    raise AssertionError(f"a socket client exited ({proc.returncode})")
            return ready()

        await wait_until(all_ready, within=600, interval=0.5, what="the viewers to connect")
        self.connected = sum(
            json.loads((self.rig.work / f"sockets-{i}.ready").read_text())["connected"]
            for i in range(len(procs))
        )
        return procs

    async def clock_offset(self) -> None:
        samples = []
        async with self.rig.admin.connect() as conn:
            for _ in range(50):
                sent = time.time() * 1000
                value = (
                    await conn.execute(text("SELECT extract(epoch FROM clock_timestamp()) * 1000"))
                ).scalar_one()
                samples.append(ClockSample(sent, float(value), time.time() * 1000))
        self.offsets.append(db_offset_ms(samples))

    async def start_drops(self) -> None:
        """The engine starts them, as in production: their start moves to now, and within a tick it sets LIVE,
        the first deadline and the genesis hash, and publishes `drop.started` (no funding gate since B25a)."""
        async with tx(self.rig.app) as conn:
            await conn.execute(
                text(
                    "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                    "WHERE id = ANY(:ids) AND status = 'SCHEDULED'"
                ),
                {"ids": self.drops},
            )

        async def live() -> bool:
            async with self.rig.app.connect() as conn:
                rows = await conn.execute(
                    text("SELECT count(*) FROM drops WHERE id = ANY(:ids) AND status = 'LIVE'"),
                    {"ids": self.drops},
                )
                return int(rows.scalar_one()) == len(self.drops)

        await wait_until(live, within=30, interval=0.1, what="the engine to start the drops")

    async def sample(self, stop: asyncio.Event) -> None:
        """The lock queue every 100 ms, the audit lock every 10 ms (S3 only), CPU and memory every 5 s."""
        pids = {p.name: p.popen.pid for p in self.stack.procs}
        waiting: dict[int, float] = {}
        last_ps = last_queue = 0.0
        while not stop.is_set():
            t = time.monotonic()
            try:
                async with self.rig.admin.connect() as conn:  # a new transaction each time: a fresh view
                    if self.scenario.signup_rate:
                        rows = await conn.execute(
                            text(
                                "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                                "AND classid = :hi AND objid = :lo AND objsubid = 1"
                            ),
                            {"hi": AUDIT_KEY_HI, "lo": AUDIT_KEY_LO},
                        )
                        now_waiting = {int(pid) for (pid,) in rows}
                        self.audit_waiters_max = max(self.audit_waiters_max, len(now_waiting))
                        for pid in now_waiting - waiting.keys():
                            waiting[pid] = t
                        for pid in set(waiting) - now_waiting:
                            self.audit_waits_ms.append((t - waiting.pop(pid)) * 1000)
                    if t - last_queue >= 0.1:
                        last_queue = t
                        queue = await conn.execute(
                            text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'")
                        )
                        self.lock_queue.append(int(queue.scalar_one()))
            except Exception:  # the database is away (C3's failover): count the round, keep sampling the rest
                self.sample_misses += 1
            if t - last_ps >= 5:
                last_ps = t
                self._ps(pids)
                self.load.append(os.getloadavg()[0])
            await asyncio.sleep(0.01 if self.scenario.signup_rate else 0.1)

    def _ps(self, pids: Mapping[str, int]) -> None:
        out = subprocess.run(  # fixed argv: ps of our own children
            ["ps", "-o", "pid=,%cpu=,rss=", "-p", ",".join(str(p) for p in pids.values())],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        names = {pid: name for name, pid in pids.items()}
        for line in out.splitlines():
            parts = line.split()
            if len(parts) == 3 and int(parts[0]) in names:
                self.cpu.setdefault(names[int(parts[0])], []).append((float(parts[1]), int(parts[2]) / 1024))

    async def bid(self, fault: Callable[[Run], Awaitable[None]] | None = None) -> None:
        sc = self.scenario
        total = sum(seconds for _, seconds in sc.phases())
        signups: subprocess.Popen[bytes] | None = None
        faulted: asyncio.Task[None] | None = None
        for step, (rate, seconds) in enumerate(sc.phases()):
            start_at = time.time() + 2
            if step == 0:
                self.started_at = start_at
                if sc.signup_rate:
                    signups = self._client("signups", "signups", self._signup_config(start_at))
                if fault is not None:
                    faulted = asyncio.create_task(_after(start_at, fault, self))
            self.secrets.update(t for tokens in self.tokens.values() for t in tokens)
            procs = [
                self._client("bids", f"bids-{step}-{i}", self._bid_config(step, i, rate, seconds, start_at))
                for i in range(sc.bid_clients)
            ]
            for proc in procs:
                await asyncio.wait_for(asyncio.to_thread(proc.wait), timeout=seconds + 240)
            self.steps.append({"rate": rate, "seconds": seconds, "start": start_at})
            for i in range(sc.bid_clients):
                result = json.loads((self.rig.work / f"bids-{step}-{i}.result").read_text())
                self.bids += [{**r, "step": step} for r in result["records"]]
                self.bids_offered += result["offered"]
                self.bids_starved += result["starved"]
                self.bids_shed += result.get("shed", 0)
                for drop, numbers in result["next"].items():
                    for position, number in enumerate(numbers):
                        self.next_bid[drop][i + position * sc.bid_clients] = number
        if faulted is not None:
            await faulted
        if signups is not None:
            budget = max(sc.signup_after_s + sc.signup_seconds - total, 0) + 240
            await asyncio.wait_for(asyncio.to_thread(signups.wait), timeout=budget)
            self.signups = json.loads((self.rig.work / "signups.result").read_text())["records"]

    def _bid_config(self, step: int, i: int, rate: float, seconds: float, start_at: float) -> dict[str, Any]:
        sc = self.scenario
        share = {
            drop: [
                [token, self.next_bid[drop][j]] for j, token in enumerate(tokens) if j % sc.bid_clients == i
            ]
            for drop, tokens in self.tokens.items()
        }
        return {
            "apis": [a.url for a in self.apis],
            "addresses": self._addresses(),
            "bidders": share,
            "rate": rate / sc.bid_clients,
            "seconds": seconds,
            "start_at": start_at,
            "seed": 1000 * step + i,
            "out": str(self.rig.work / f"bids-{step}-{i}.result"),
        }

    def _signup_config(self, start_at: float) -> dict[str, Any]:
        sc = self.scenario
        return {
            "apis": [a.url for a in self.apis],
            "addresses": self._addresses(),
            "rate": sc.signup_rate,
            "seconds": sc.signup_seconds,
            "start_at": start_at + sc.signup_after_s,
            "msisdn_first": 80_000_000,
            "version": CONSENT_VERSION,
            "seed": 7,
            "out": str(self.rig.work / "signups.result"),
        }

    async def wait_closed(self, within: float = 120) -> None:
        async def closed() -> bool:
            async with self.rig.app.connect() as conn:
                rows = await conn.execute(
                    text("SELECT count(*) FROM drops WHERE id = ANY(:ids) AND status IN ('LIVE', 'PAUSED')"),
                    {"ids": self.drops},
                )
                return int(rows.scalar_one()) == 0

        await wait_until(closed, within=within, interval=0.5, what="every drop to close")

    async def stop_viewers(self, procs: list[subprocess.Popen[bytes]]) -> None:
        """Gives the viewers time to see the close (and any reconnect to finish), then stops them."""
        await asyncio.sleep(self.scenario.settle_s)
        (self.rig.work / "stop").write_text("stop")
        for proc in procs:
            await asyncio.wait_for(asyncio.to_thread(proc.wait), timeout=180)
        for i in range(len(procs)):
            self.viewers += json.loads((self.rig.work / f"sockets-{i}.result").read_text())

    async def due_in(self, drop: uuid.UUID, seconds: float) -> float:
        """Moves a LIVE quiet drop's deadline to `seconds` from now on the DB clock (the engine arms the close
        at its next tick) and returns that deadline in host seconds."""
        async with tx(self.rig.app) as conn:
            row = await conn.execute(
                text(
                    "UPDATE drops SET deadline_at = date_trunc('milliseconds', clock_timestamp()) "
                    "+ make_interval(secs => :s) WHERE id = :d AND status = 'LIVE' "
                    "RETURNING extract(epoch FROM deadline_at) * 1000"
                ),
                {"d": drop, "s": seconds},
            )
            deadline_db_ms = float(row.scalar_one())
        return (deadline_db_ms + self._offset()) / 1000

    def _offset(self) -> float:
        """Host ms − DB ms, the mean of the samples so far."""
        return sum(o for o, _ in self.offsets) / len(self.offsets) if self.offsets else 0.0

    def close_stack(self) -> None:
        """Stops the processes, first noting any that died during the run without the test killing it, then
        any that hung on SIGTERM or exited badly when stopped (`Stack.close`)."""
        self.died = sorted(p.name for p in self.stack.procs if not p.alive() and not p.killed)
        self.shutdown = self.stack.close()

    def commit_unknown_ids(self) -> set[str]:
        """Request ids of the APIs' `db_commit_outcome_unknown` lines: the 500 contract 0.12.2 prescribes
        for a COMMIT whose connection was lost."""
        return {
            str(line.get("request_id"))
            for proc in self.apis
            for line in proc.lines()
            if line.get("event") == "db_commit_outcome_unknown"
        }

    def server_errors(self) -> dict[str, int]:
        """Bid answers ≥ 500 that aren't a 503 with `Retry-After`: those a lost COMMIT explains (its request
        id logged `db_commit_outcome_unknown`), and the rest, which a correct run has none of."""
        explained = self.commit_unknown_ids()
        counts = {"commit_outcome_unknown": 0, "unexplained": 0}
        for b in self.bids:
            if b["status"] < 500 or (b["status"] == 503 and b.get("retry_after")):
                continue
            lost_commit = b["status"] == 500 and b.get("rid") in explained
            counts["commit_outcome_unknown" if lost_commit else "unexplained"] += 1
        return counts

    def scrub(self) -> None:
        """The client configs hold access tokens: they never outlive the run."""
        for path in self.rig.work.glob("bids-*.json"):  # bids-<step>-<client>.json
            path.unlink()

    # ---------------------------------------------------------------- the figures
    async def compute(self) -> dict[str, Any]:
        sc = self.scenario
        offset = sum(o for o, _ in self.offsets) / len(self.offsets)
        accepted: dict[str, dict[int, float]] = {}
        closes: dict[str, tuple[float | None, str | None, int]] = {}
        async with snapshot(self.rig.readonly) as conn:
            for drop in self.drops:
                rows = await conn.execute(
                    text("SELECT seq, extract(epoch FROM accepted_at) * 1000 FROM bids WHERE drop_id = :d"),
                    {"d": drop},
                )
                accepted[str(drop)] = {int(seq): float(at) for seq, at in rows}
                row = (
                    await conn.execute(
                        text(
                            "SELECT extract(epoch FROM closed_at) * 1000, status, last_seq "
                            "FROM drops WHERE id = :d"
                        ),
                        {"d": drop},
                    )
                ).one()
                closes[str(drop)] = (None if row[0] is None else float(row[0]), str(row[1]), int(row[2]))
            drifts = await conn.execute(
                text(
                    "SELECT entity_id, (data->>'driftMs')::float, extract(epoch FROM at) * 1000 "
                    "FROM audit_log WHERE action = 'drop.closed' AND entity_id = ANY(:ids)"
                ),
                {"ids": self.drops},
            )
            # B07: `driftMs` = the close's commit time − the deadline; `at` is when the engine wrote it
            close_audit = {str(e): (None if d is None else float(d), float(at)) for e, d, at in drifts}
            drift_ms = [d for d, _ in close_audit.values() if d is not None]
        accepted_bids = [b for b in self.bids if b["status"] == 201]
        times = [self.started_at + b["t"] for b in accepted_bids]
        errors = self.server_errors()
        statuses = Counter(f"{b['status']} {b.get('code') or ''}".strip() for b in self.bids)
        fanout: list[float] = []
        close_ms: list[float] = []
        for viewer in self.viewers:
            if viewer["sampled"]:
                fanout += fanout_latencies(
                    viewer["deliveries"], accepted[viewer["drop"]], offset, every=sc.every
                )
            closed_at = closes[viewer["drop"]][0]
            if viewer["end_ms"] is not None and closed_at is not None:
                close_ms.append(viewer["end_ms"] - (closed_at + offset))
        unexpected = Counter(code for v in self.viewers for code in v["closes"])
        held = sum(1 for v in self.viewers if v["connected"] and not v["closes"] and not v["errors"])
        final_seq = {d: c[2] for d, c in closes.items()}
        self.figures = {
            "scenario": {k: v for k, v in sc.__dict__.items() if not isinstance(v, Mapping)},
            "sockets": {
                "count": sc.sockets,
                "connected": self.connected,
                "held": held if sc.drops == 1 else round(held / sc.drops),
                "held_total": held,
                "unexpected_closes": {str(code): n for code, n in sorted(unexpected.items())},
                "reconnects": sum(v["reconnects"] for v in self.viewers),
                "resyncs": sum(v["resyncs"] for v in self.viewers),
                "errors": dict(sum((Counter(v["errors"]) for v in self.viewers), Counter())),
                "saw_the_end": sum(1 for v in self.viewers if v["end_ms"] is not None),
                "behind": sum(1 for v in self.viewers if v["last"] < final_seq[v["drop"]]),
            },
            "bids": {
                "offered": self.bids_offered,
                "starved": self.bids_starved,
                "shed": self.bids_shed,
                "sent": len(self.bids),
                "outcomes": dict(statuses),
                "achieved_per_s": per_second(times),
                "http_ms": percentiles([b["ms"] for b in self.bids if b["status"]]),
                "http_ms_accepted": percentiles([b["ms"] for b in accepted_bids]),
                "server_errors_without_retry_after": errors["unexplained"],
                "commit_outcome_unknown": errors["commit_outcome_unknown"],
                "unanswered": sum(1 for b in self.bids if b["status"] == 0),
            },
            "fanout_ms": percentiles(fanout),
            "close_ms": percentiles(close_ms),
            "engine_drift_ms": percentiles(drift_ms),
            "drops": {
                d: {
                    "status": c[1],
                    "bids": c[2],
                    "drift_ms": close_audit.get(d, (None, 0.0))[0],
                    # host time of the close's audit row (DB ms moved by the offset), for the chaos bounds
                    "closed_host_s": (close_audit[d][1] + offset) / 1000 if d in close_audit else None,
                    # the deadline it closed at (closed_at = deadline_at), on the host clock
                    "deadline_host_s": None if c[0] is None else (c[0] + offset) / 1000,
                }
                for d, c in closes.items()
            },
            "lock_queue": {
                "max": max(self.lock_queue, default=0),
                "mean": round(sum(self.lock_queue) / max(1, len(self.lock_queue)), 2),
            },
            "cpu_pct": {
                name: percentiles([c for c, _ in series]) for name, series in sorted(self.cpu.items())
            },
            "rss_mib_max": {
                name: round(max(r for _, r in series), 1) for name, series in sorted(self.cpu.items())
            },
            "load_avg": {"max": max(self.load, default=0.0), "first": self.load[0] if self.load else None},
            "sample_misses": self.sample_misses,
            "clock": {
                "offsets_ms": [round(o, 2) for o, _ in self.offsets],
                "rtt_ms": [round(r, 2) for _, r in self.offsets],
            },
            "notes": self.notes,
        }
        if self.signups:
            self.figures["signups"] = _signup_figures(
                self.signups, self.audit_waits_ms, self.audit_waiters_max
            )
        self.figures["verdicts"] = verdicts(self.figures)
        return self.figures

    # ---------------------------------------------------------------- the checks (plan §4.4)
    async def check(self, *, secrets: set[str] | None = None) -> list[str]:
        """What was wrong (empty: the run was correct). What it counted on the way goes into `figures`."""
        problems: list[str] = []
        async with snapshot(self.rig.readonly) as conn:
            violations = await check_all(conn)
            problems += [f"invariant {v.kind}" for v in violations]
            rows = await conn.execute(
                text("SELECT id FROM bids WHERE drop_id = ANY(:ids)"), {"ids": self.drops}
            )
            in_log = Counter(str(bid) for (bid,) in rows)
            rows = await conn.execute(
                text(
                    "SELECT idempotency_key, outcome, reason, bid_id::text, "
                    "extract(epoch FROM received_at) * 1000 FROM bid_attempts WHERE drop_id = ANY(:ids)"
                ),
                {"ids": self.drops},
            )
            offset = self._offset()
            stored = {str(k): Stored(str(o), r, b, float(at) + offset) for k, o, r, b, at in rows}
            phones = [str(m) for (m,) in await conn.execute(text("SELECT msisdn FROM users"))]
        acknowledged = [b["bid"] for b in self.bids if b["status"] == 201]
        missing = [bid for bid in acknowledged if in_log[bid] != 1]
        if missing:
            problems.append(f"{len(missing)} acknowledged bids missing from the log")
        if len(set(acknowledged)) != len(acknowledged):
            problems.append("a bid id was acknowledged twice")
        problems += self._answers_match(stored)
        errors = self.server_errors()
        if errors["unexplained"]:
            problems.append(
                f"{errors['unexplained']} bid answers were 5xx without 503 + Retry-After, and no lost COMMIT "
                "explains them"
            )
        unanswered = Counter(str(b.get("code")) for b in self.bids if b["status"] == 0)
        if unanswered:
            problems.append(f"{sum(unanswered.values())} bid requests got no answer: {dict(unanswered)}")
        if self.died:
            problems.append(f"processes died that the test didn't kill: {self.died}")
        if self.shutdown:
            problems.append(f"processes that didn't stop cleanly: {self.shutdown}")
        unhandled = self._unhandled()
        if unhandled:
            problems.append(f"{unhandled} unhandled_exception lines that no lost COMMIT explains")
        if self.signups:
            bad_signups = self.figures["signups"]["server_errors_without_retry_after"]
            if bad_signups:
                problems.append(f"{bad_signups} signup answers were 5xx without 503 + Retry-After")
            if lost_signups := self.figures["signups"]["transport_errors"]:
                problems.append(f"{lost_signups} signup requests got no answer")
        if self.scenario.sockets:
            viewers = self.figures["sockets"]
            if viewers["connected"] != self.scenario.sockets:
                problems.append(f"only {viewers['connected']} of {self.scenario.sockets} viewers connected")
            if viewers["behind"]:
                problems.append(f"{viewers['behind']} viewers ended behind their drop's last bid")
            if viewers["saw_the_end"] != viewers["connected"]:
                problems.append(
                    f"{viewers['connected'] - viewers['saw_the_end']} viewers never saw the close"
                )
        known = (secrets or set()) | self.secrets | {t for ts in self.tokens.values() for t in ts}
        outputs = sorted(self.rig.work.glob("*.out"))  # what each client process printed
        hits = scan(self.stack.log_files(), secrets=known, phones=phones, quiet=outputs)
        if hits:
            problems.append(f"PII scan: {[str(h) for h in hits[:10]]}")
        self.figures["problems"] = problems
        return problems

    def _answers_match(self, stored: Mapping[str, Stored]) -> list[str]:
        """Plan §4.4 (B12 money review F2): each answer agrees with what `bid_attempts` stored for its key.
        The key's last answer decides: a 201 is ACCEPTED with that bid, a 409 is REJECTED with that reason (it
        wrote no bid), any other answer stored nothing, unless an answer for the key may have committed (a
        500 or a lost answer, then retried with the key): then only a decision is held to it."""
        by_key: dict[str, list[dict[str, Any]]] = {}
        for b in self.bids:
            by_key.setdefault(str(b["key"]), []).append(b)
        wrong: Counter[str] = Counter()
        replays = 0
        for key, answers in by_key.items():
            last, row = answers[-1], stored.get(key)
            status = last["status"]
            if status == 201:
                ok = row is not None and row.outcome == "ACCEPTED" and row.bid == last["bid"]
            elif status == 409:
                ok = row is not None and row.outcome == "REJECTED" and row.reason == last.get("code")
            else:
                ok = row is None or any(unsure(a) for a in answers)
            if not ok:
                wrong[f"{status} {last.get('code') or ''}".strip()] += 1
            if len(answers) > 1 and row is not None and status in (201, 409):
                # stored before the first retry was sent: the first try committed and the retry got its answer
                replays += row.received_host_ms < answers[1]["at"] * 1000
        undecided = sum(
            1
            for answers in by_key.values()
            if any(unsure(a) for a in answers) and answers[-1]["status"] not in (201, 409)
        )
        bids = self.figures.setdefault("bids", {})
        bids["retried_with_the_same_key"] = sum(1 for answers in by_key.values() if len(answers) > 1)
        bids["replays"] = replays
        bids["undecided_after_a_maybe"] = undecided
        problems = [
            f"{n} bid answers '{kind}' disagree with what bid_attempts stored for their key"
            for kind, n in sorted(wrong.items())
        ]
        if undecided:  # B12 re-reviews M1: what may have committed must end decided, so it is checked above
            problems.append(f"{undecided} bids that may have committed never got a decision for their key")
        return problems

    def _unhandled(self) -> int:
        """`unhandled_exception` lines (the 500 handler's) in any process's log, but a lost COMMIT's."""
        explained = self.commit_unknown_ids()
        return sum(
            1
            for proc in self.stack.procs
            for line in proc.lines()
            if line.get("event") == "unhandled_exception" and str(line.get("request_id")) not in explained
        )


async def _after(epoch_s: float, fault: Callable[[Run], Awaitable[None]], run: Run) -> None:
    await asyncio.sleep(max(0.0, epoch_s - time.time()))
    await fault(run)


def _signup_figures(records: list[dict[str, Any]], waits: list[float], waiters_max: int) -> dict[str, Any]:
    logins = [a for r in records for a in r.get("login_attempts", [])]
    consents = [a for r in records for a in r.get("consent_attempts", [])]

    def bad(attempts: list[list[Any]]) -> int:
        return sum(1 for status, _, retry in attempts if status >= 500 and not (status == 503 and retry))

    return {
        "users": len(records),
        "consented": sum(1 for r in records if any(a[0] == 204 for a in r.get("consent_attempts", []))),
        "login_ms": percentiles([a[1] for a in logins]),
        "consent_ms": percentiles([a[1] for a in consents]),
        "login_statuses": dict(Counter(str(a[0]) for a in logins)),
        "consent_statuses": dict(Counter(str(a[0]) for a in consents)),
        "rate_503": round(
            sum(1 for a in logins + consents if a[0] == 503) / max(1, len(logins + consents)), 4
        ),
        "server_errors_without_retry_after": bad(logins) + bad(consents),
        "transport_errors": sum(
            len(r.get("login_errors", [])) + len(r.get("consent_errors", [])) for r in records
        ),
        "audit_lock": {
            "waits_10ms_or_more": len(waits),
            "longest_ms": round(max(waits, default=0.0), 1),
            "waiters_max": waiters_max,
        },
    }


def _jwt_keys(keys: KeySet) -> JwtKeys:
    return load_jwt_keys(keys.jwt_private, keys.jwt_public)


def local_ports() -> int | None:
    """How many local ports one address can connect from, where that is the limit: macOS gives each outgoing
    connection its own port from `net.inet.ip.portrange` (16,384 by default), whatever the destination. Linux
    reuses a port for another destination, so it has no such ceiling here (None)."""
    if sys.platform != "darwin":
        return None
    values = []
    for name in ("net.inet.ip.portrange.first", "net.inet.ip.portrange.last"):
        out = subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, check=False)
        values.append(int(out.stdout.strip()))
    return values[1] - values[0] + 1


def fits(scenario: Scenario) -> None:
    """Fail fast, before seeding, when this host can't open the run's connections (B12: a 20,000-viewer run on
    macOS ran out of ports, and every bid then failed to connect)."""
    ports = local_ports()
    if ports is not None and scenario.ports_needed() > ports:
        raise AssertionError(
            f"{scenario.name} needs about {scenario.ports_needed()} local ports at once and this host has "
            f"{ports} (net.inet.ip.portrange): lower DROP_LOAD_SOCKETS, or run it on Linux"
        )


async def run_scenario(
    rig: Rig,
    scenario: Scenario,
    *,
    fault: Callable[[Run], Awaitable[None]] | None = None,
    stack_env: Mapping[str, str] | None = None,
) -> Run:
    """Seed, start, connect, bid, close, measure. The processes are stopped before it returns."""
    fits(scenario)
    stack = Stack(rig.urls, rig.keys, rig.redis_url, rig.work / "logs", env=dict(stack_env or {}))
    run = Run(scenario, rig, stack)
    stop = asyncio.Event()
    sampler: asyncio.Task[None] | None = None
    viewers: list[subprocess.Popen[bytes]] = []
    try:
        await run.seed()
        await run.start()
        viewers = await run.connect_viewers()
        await run.clock_offset()
        await run.start_drops()
        sampler = asyncio.create_task(run.sample(stop))
        await run.bid(fault)
        await run.wait_closed()
        await run.stop_viewers(viewers)
        await run.clock_offset()
    finally:
        stop.set()
        if sampler is not None:
            with contextlib.suppress(Exception):
                await sampler
        for proc in viewers:
            if proc.poll() is None:
                proc.kill()
        run.scrub()
        run.close_stack()
    await run.compute()
    return run
