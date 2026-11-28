"""B08 criterion 3: 5,000 sockets on one drop with 50 bids/s → p95 commit → client < 1 s (numbers: report).

- **The gateway** runs as a subprocess, as in production: uvicorn with `--no-proxy-headers --no-access-log
  --ws-per-message-deflate false --ws-max-size 4096`, the read-only role, runtime validation off.
  `DROP_FANOUT_GATEWAYS` (default 1) runs more, each client process using one of them (plan D19).
- **The sockets**: `DROP_FANOUT_CLIENTS` (5) client subprocesses (`_ws_load_client.py`) share
  `DROP_FANOUT_SOCKETS` (5,000) sockets of as many players (a user, a session and an ACTIVE registration each:
  B21a, the room is players only), all subscribed to one LIVE drop before the first bid.
- **The bids**: Poisson arrivals at `DROP_FANOUT_RATE` (50/s) for `DROP_FANOUT_S` (30 s) through
  `bids.service.place_bid` (the real transaction: outbox rows in it), from funded, registered bidders; each
  waits in a queue between its bids, so nobody bids while leading. The outbox relay runs in this process with
  its production settings (`RELAY_IDLE_MS` 50).
- **Latency** per (socket, bid) = the client's receive time − the bid's `accepted_at`. `accepted_at` is the DB
  clock a few ms before COMMIT, so it slightly overstates; it goes to the host clock through the lowest-RTT
  offset of 50 timed `clock_timestamp()` reads, before and after (their drift is reported). A coalesced
  message delivers every bid it covers (`fromSeq…seq`) at its arrival, so the coalescing wait counts.
- **Asserts**: p95 < 1,000 ms; every socket got every bid (no gap, nothing missing) and was never closed; at
  most 5 `bid` messages per socket in any 1 s window (+1 for the edges). Writes `build/gateway_fanout.json`.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import socket
import subprocess
import sys
import time
import uuid
from collections import Counter
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.modules.bids.service import BidCommand, place_bid
from app.modules.invariants.interface import check_all
from app.modules.live.tickets import issue
from app.modules.outbox.interface import RedisPublisher, run_relay
from app.shared.db import create_engine, snapshot
from app.shared.idempotency import request_hash
from tests._api import start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders
from tests._db import DbUrls, set_test_flags
from tests._gateway import viewers
from tests._keys import KeySet
from tests._perf import report as perf_report

pytestmark = [pytest.mark.slow, pytest.mark.perf]  # B13: make perf, without coverage

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build"
SOCKETS = int(os.environ.get("DROP_FANOUT_SOCKETS", "5000"))
RATE = float(os.environ.get("DROP_FANOUT_RATE", "50"))
SECONDS = float(os.environ.get("DROP_FANOUT_S", "30"))
CLIENTS = int(os.environ.get("DROP_FANOUT_CLIENTS", "5"))
GATEWAYS = int(os.environ.get("DROP_FANOUT_GATEWAYS", "1"))
CRITERION_P95_MS = 1000.0
MAX_BID_MESSAGES_PER_S = 5 + 1  # 5 per second (GATEWAY_BID_INTERVAL_MS 200), +1 for a window's edges
DRAIN_S = 3.0


def _pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(p / 100 * (len(ordered) - 1)))] if ordered else float("nan")


def _summary(values: list[float]) -> dict[str, float]:
    return {
        "p50": round(_pct(values, 50), 1),
        "p95": round(_pct(values, 95), 1),
        "p99": round(_pct(values, 99), 1),
        "max": round(max(values), 1) if values else float("nan"),
    }


def _hist_pct(hist: Counter[int], total: int, p: float) -> float:
    """The p-th percentile of a histogram of whole milliseconds."""
    target = p / 100 * total
    seen = 0
    for ms in sorted(hist):
        seen += hist[ms]
        if seen >= target:
            return float(ms)
    return float("nan")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _child_env(**extra: str) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "PYTHONPATH": str(ROOT),
        **extra,
    }


def _spawn_gateway(urls: DbUrls, redis_url: str, port: int, log_dir: Path) -> subprocess.Popen[bytes]:
    env = _child_env(
        DROP_ENV="test",
        DATABASE_URL=urls.app,
        GATEWAY_DATABASE_URL=urls.readonly,
        REDIS_URL=redis_url,
        GATEWAY_VALIDATE_OUTGOING="false",
        GATEWAY_MAX_SOCKETS="100000",
        LOG_JSON="true",
        LOG_LEVEL="WARNING",
    )
    log = (log_dir / f"gateway-{port}.log").open("wb")
    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.entrypoints.gateway:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--no-proxy-headers",
        "--no-access-log",
        "--ws-per-message-deflate",
        "false",
        "--ws-max-size",
        "4096",
        "--backlog",
        "4096",
        "--log-level",
        "warning",
    ]
    proc = subprocess.Popen(cmd, cwd=str(log_dir), env=env, stdout=log, stderr=subprocess.STDOUT)
    log.close()
    return proc


def _spawn_client(
    i: int, tickets: list[str], url: str, drop: uuid.UUID, work: Path
) -> subprocess.Popen[bytes]:
    (work / f"tickets-{i}").write_text("\n".join(tickets))
    log = (work / f"client-{i}.log").open("wb")
    proc = subprocess.Popen(  # our own interpreter and module, fixed arguments
        [
            sys.executable,
            "-m",
            "tests.concurrency._ws_load_client",
            "--url",
            url,
            "--tickets",
            str(work / f"tickets-{i}"),
            "--drop",
            str(drop),
            "--ready",
            str(work / f"ready-{i}"),
            "--stop",
            str(work / "stop"),
            "--out",
            str(work / f"out-{i}"),
        ],
        cwd=str(ROOT),
        env=_child_env(),
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    log.close()
    return proc


async def _wait_ready(port: int, within: float = 60) -> None:
    deadline = time.monotonic() + within
    async with httpx.AsyncClient() as http:
        while True:
            try:
                if (await http.get(f"http://127.0.0.1:{port}/readyz")).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                raise AssertionError(f"gateway on {port} never became ready")
            await asyncio.sleep(0.2)


def _ps(pid: int) -> tuple[float, int]:
    """(CPU seconds, RSS KiB) of a process (`ps`, on macOS and Linux)."""
    out = subprocess.run(
        ["ps", "-o", "time=,rss=", "-p", str(pid)], capture_output=True, text=True, check=True
    )
    cpu, rss = out.stdout.split()
    parts = [float(x) for x in cpu.replace("-", ":").split(":")]
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds, int(rss)


async def _db_offset(engine: AsyncEngine, n: int = 50) -> tuple[float, float]:
    """(DB clock − host clock in ms, the round trip of that sample): the lowest round trip of `n` reads."""
    best: tuple[float, float] | None = None
    async with engine.connect() as conn:
        for _ in range(n):
            sent = time.time() * 1000
            db = float(
                (await conn.execute(text("SELECT extract(epoch FROM clock_timestamp()) * 1000"))).scalar_one()
            )
            received = time.time() * 1000
            rtt = received - sent
            if best is None or rtt < best[1]:
                best = (db - (sent + received) / 2, rtt)
    assert best is not None
    return best


@pytest.fixture
async def engine(clean_db: DbUrls) -> AsyncIterator[AsyncEngine]:
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    eng = create_engine(clean_db.app, pool_size=20, max_overflow=0)
    yield eng
    await eng.dispose()


async def _bid_at_rate(engine: AsyncEngine, drop: uuid.UUID, bidders: list[Bidder]) -> Counter[str]:
    used: Counter[uuid.UUID] = Counter()
    statuses: Counter[str] = Counter()
    idle: asyncio.Queue[Bidder] = asyncio.Queue()
    for b in bidders:
        idle.put_nowait(b)
    rng = random.Random(11)  # noqa: S311 - arrival times, not security

    async def one() -> None:
        bidder = await idle.get()
        n = used[bidder.user_id] + 1
        body = {"expectedBidNumber": n, "useFreeToken": False}
        cmd = BidCommand(
            user_id=bidder.user_id,
            drop_id=drop,
            key=str(uuid.uuid4()),
            expected_bid_number=n,
            use_free_token=False,
            request_hash=request_hash("POST", f"/drops/{drop}/bids", body),
        )
        result = await place_bid(engine, cmd, may_retry=None, ceiling=None)
        statuses[str(result.status_code) if result.status_code == 201 else result.body["code"]] += 1
        used[bidder.user_id] += 1
        if used[bidder.user_id] < len(DEFAULT_LADDER_SANTIM):
            idle.put_nowait(bidder)

    tasks: list[asyncio.Task[None]] = []
    start = time.perf_counter()
    at = 0.0
    while at < SECONDS:
        delay = start + at - time.perf_counter()
        if delay > 0:
            await asyncio.sleep(delay)
        tasks.append(asyncio.create_task(one()))
        at += rng.expovariate(RATE)
    await asyncio.gather(*tasks)
    return statuses


async def test_5000_sockets_50_bids_per_s_p95_under_1s(
    engine: AsyncEngine,
    clean_db: DbUrls,
    telebirr_keys: KeySet,
    redis_url: str,
    readonly_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    rig, lifespan = await start_api(engine, telebirr_keys, clean_db, redis_url)  # its keys and settings
    try:
        drop = await live_drop(engine)
        needed = int(RATE * SECONDS * 1.5 / len(DEFAULT_LADDER_SANTIM)) + 50
        bidders = await make_bidders(engine, rig.jwt_keys, rig.settings, drop, max(300, needed))
        players = await viewers(engine, rig.settings, drop, SOCKETS)  # B21a: the room's sockets
        relay_idle_s = rig.settings.relay_idle_ms / 1000
    finally:
        await stop_api(rig, lifespan)
    redis = Redis.from_url(redis_url, socket_timeout=5.0)
    ports = [_free_port() for _ in range(GATEWAYS)]
    gateways = [_spawn_gateway(clean_db, redis_url, port, tmp_path) for port in ports]
    clients: list[subprocess.Popen[bytes]] = []
    stop_relay = asyncio.Event()
    relay: asyncio.Task[None] | None = None
    try:
        for port in ports:
            await _wait_ready(port)
        per_client = [SOCKETS // CLIENTS + (1 if i < SOCKETS % CLIENTS else 0) for i in range(CLIENTS)]
        claims = iter(players)
        for i, count in enumerate(per_client):
            tickets = [
                (await issue(redis, next(claims), ttl_s=300, timeout_s=5.0, now=datetime.now(UTC))).ticket
                for _ in range(count)
            ]
            clients.append(
                _spawn_client(i, tickets, f"ws://127.0.0.1:{ports[i % GATEWAYS]}/v1/live", drop, tmp_path)
            )
        connect_started = time.monotonic()
        while not all((tmp_path / f"ready-{i}").exists() for i in range(CLIENTS)):
            assert time.monotonic() - connect_started < 300, "the clients never connected"
            for proc in clients:
                assert proc.poll() is None, (tmp_path / "client-0.log").read_text()[-2000:]
            await asyncio.sleep(0.2)
        connect_s = time.monotonic() - connect_started
        ready = [json.loads((tmp_path / f"ready-{i}").read_text()) for i in range(CLIENTS)]
        assert sum(r["connected"] for r in ready) == SOCKETS, ready
        connect_ms = [ms for r in ready for ms in r["connect_ms"]]

        relay = asyncio.create_task(
            run_relay(engine, RedisPublisher(redis, 1.0), stop_relay, batch=500, idle_s=relay_idle_s)
        )
        offset_before = await _db_offset(engine)
        cpu_before = [_ps(g.pid) for g in gateways]
        bidding_started = time.perf_counter()
        statuses = await _bid_at_rate(engine, drop, bidders)
        bidding_s = time.perf_counter() - bidding_started
        await asyncio.sleep(DRAIN_S)
        cpu_after = [_ps(g.pid) for g in gateways]
        offset_after = await _db_offset(engine)
        (tmp_path / "stop").write_text("stop")
        for proc in clients:
            await asyncio.to_thread(proc.wait, 120)
        outs = [json.loads((tmp_path / f"out-{i}").read_text()) for i in range(CLIENTS)]
    finally:
        (tmp_path / "stop").write_text("stop")
        stop_relay.set()
        if relay is not None:
            await asyncio.wait_for(relay, timeout=30)
        for proc in clients:
            if proc.poll() is None:
                proc.kill()
        for g in gateways:
            g.terminate()
            try:
                g.wait(timeout=15)
            except subprocess.TimeoutExpired:
                g.kill()
        await redis.aclose()

    async with engine.connect() as conn:
        commits = {
            int(r.seq): float(r.at)
            for r in await conn.execute(
                text("SELECT seq, extract(epoch FROM accepted_at) * 1000 AS at FROM bids WHERE drop_id = :d"),
                {"d": drop},
            )
        }
        published = {
            int(r.seq): float(r.at)
            for r in await conn.execute(
                text(
                    "SELECT (payload->>'seq')::int AS seq, extract(epoch FROM published_at) * 1000 AS at "
                    "FROM outbox WHERE topic = :t AND payload->>'type' = 'bid' AND published_at IS NOT NULL"
                ),
                {"t": f"drop.{drop}"},
            )
        }
    offset = (offset_before[0] + offset_after[0]) / 2  # DB − host, ms
    last = max(commits)
    assert set(commits) == set(range(1, last + 1))
    hist: Counter[int] = Counter()
    gateway_part: list[float] = []
    problems: list[str] = []
    max_rate = 0
    total = 0
    sample_socket = 0
    for out in outs:
        for sock in out:
            if sock["close_code"] is not None or sock["error"]:
                problems.append(f"closed {sock['close_code']} / {sock['error']}")
                continue
            seen = sock["snapshot_seq"]
            assert seen == 0, sock["snapshot_seq"]
            times = []
            for recv, first, seq in sock["bids"]:
                if seq <= seen:
                    continue
                if first > seen + 1:
                    problems.append(f"gap after {seen}: {first}..{seq}")
                    break
                for s in range(seen + 1, seq + 1):
                    latency = recv - (commits[s] - offset)
                    hist[max(0, int(latency))] += 1
                    total += 1
                    if sample_socket == 0 and s in published:
                        gateway_part.append(recv - (published[s] - offset))
                seen = seq
                times.append(recv)
            if seen != last:
                problems.append(f"ended at {seen} of {last}")
            j = 0
            for i, t in enumerate(times):  # the most bid messages in any 1 s window
                while times[j] < t - 1000:
                    j += 1
                max_rate = max(max_rate, i - j + 1)
            sample_socket += 1
    relay_part = [published[s] - commits[s] for s in commits if s in published]
    gateway_cpu = [round(a[0] - b[0], 1) for a, b in zip(cpu_after, cpu_before, strict=True)]
    report: dict[str, Any] = {
        "sockets": SOCKETS,
        "gateways": GATEWAYS,
        "client_processes": CLIENTS,
        "bids": last,
        "bidding_s": round(bidding_s, 1),
        "achieved_bids_per_s": round(last / bidding_s, 1),
        "bid_outcomes": dict(statuses),
        "deliveries": total,
        "latency_ms": {
            "p50": _hist_pct(hist, total, 50),
            "p95": _hist_pct(hist, total, 95),
            "p99": _hist_pct(hist, total, 99),
            "max": float(max(hist)) if hist else float("nan"),
        },
        "commit_to_relay_publish_ms": _summary(relay_part),
        "relay_publish_to_client_ms_one_socket": _summary(gateway_part),
        "max_bid_messages_per_socket_per_s": max_rate,
        "connect_and_snapshot_ms": _summary(connect_ms),
        "connect_phase_s": round(connect_s, 1),
        "gateway_cpu_s_while_bidding": gateway_cpu,
        "gateway_cpu_share_while_bidding": [round(c / (bidding_s + DRAIN_S), 2) for c in gateway_cpu],
        "gateway_rss_mib": [round(a[1] / 1024, 1) for a in cpu_after],
        "db_clock_offset_ms": {
            "before": round(offset_before[0], 1),
            "after": round(offset_after[0], 1),
            "drift": round(offset_after[0] - offset_before[0], 1),
            "rtt_ms": [round(offset_before[1], 2), round(offset_after[1], 2)],
        },
        "problems": problems[:20],
        "criterion_p95_ms": CRITERION_P95_MS,
    }
    perf_report("gateway_fanout", report)
    print("\ngateway fan-out:", json.dumps(report))  # noqa: T201 - the numbers go into the report

    assert statuses["201"] == last, statuses  # every paced bid was accepted
    assert problems == [], problems[:20]
    assert report["latency_ms"]["p95"] < CRITERION_P95_MS, report
    assert max_rate <= MAX_BID_MESSAGES_PER_S, report
    async with snapshot(readonly_engine) as conn:
        assert await check_all(conn) == []
