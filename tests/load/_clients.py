"""B12 load clients, each run as its own process (`python -m tests.load._clients <mode> --config FILE`).

- `sockets`: viewers. Each gets a spectator ticket from an API (`POST /v1/live/ticket`), opens the gateway,
  sends `sub` and keeps the drop's state as the mini-app does: on a seq gap it sends `sub` again, and when
  its socket is closed it reconnects with a new ticket (backoff 0.5 → 8 s). It notes the `closed` event (or
  a final snapshot) and, for its sampled sockets, every `bid` message as (receive ms, fromSeq, seq).
- `bids`: Poisson arrivals at `rate` per second for `seconds`, each taken by the next idle bidder of a drop
  (round-robin over the drops), sent as `POST /drops/{id}/bids` with its own Idempotency-Key and its next
  `expectedBidNumber`. A bidder bids at most 10 times and never twice at once. An answer that may have
  committed (a 500, or one lost after the request left) is retried with the **same** key, as the contract
  says, until one decides (201 or 409) or 30 s have passed (past a failover's outage); a bidder left
  undecided bids no more. At most `in_flight` requests at once: an arrival beyond that is shed and counted,
  so the client never queues what the server can't take.
- `signups`: Poisson arrivals of new users: `POST /auth/telebirr` (the mock's `test-<msisdn>` code), then
  `POST /me/consent`. A 503 or 429 with `Retry-After` is retried after that delay, at most 3 times.

The config (JSON) names the API and gateway URLs, the drops, the client addresses to send as
`X-Forwarded-For` (the test API trusts 127.0.0.1, so a pool of addresses stands for carrier NAT), and where to
write. Times are host ms (`time.time()`), the clock the scenario converts DB times to. Nothing here logs:
tokens and tickets stay in memory and in the result file the scenario deletes.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import random
import time
import uuid
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from tests.load._measure import poisson_offsets

JSON = {"Content-Type": "application/json"}
# before the request left the client: nothing was sent
RETRYABLE_TRANSPORT = frozenset({"ConnectError", "ConnectTimeout", "PoolTimeout"})
UNSURE_BUDGET_S = 30.0  # how long a key that may have committed is retried for its decision
FINAL_409 = frozenset({"FEE_CHANGED", "NO_BIDS_LEFT", "INSUFFICIENT_FUNDS"})  # this bidder is done
BACKOFF_S = (0.5, 1.0, 2.0, 4.0, 8.0)
FINAL = frozenset({"AWARDED", "NO_WINNER", "CANCELLED", "POSTPONED", "CLOSED"})


def now_ms() -> float:
    return time.time() * 1000


def _write(path: str, data: Any) -> None:
    tmp = Path(path + ".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)  # the scenario never reads half a file


def _exists(path: str) -> bool:
    return Path(path).exists()


async def _wait_until(epoch_s: float) -> None:
    delay = epoch_s - time.time()
    if delay > 0:
        await asyncio.sleep(delay)


# ------------------------------------------------------------------ sockets
@dataclass
class Viewer:
    drop: str
    gateways: list[str]  # its own first; after a failure, the next one (what the LB would do)
    api: str
    address: str
    sampled: bool
    last: int = 0
    connected_ms: float | None = None  # first connect + snapshot
    end_ms: float | None = None  # `closed`, or a snapshot in a final status
    end_seq: int | None = None
    closes: list[int] = field(default_factory=list)  # codes of the closes it didn't ask for
    reconnects: int = 0
    resyncs: int = 0
    errors: Counter[str] = field(default_factory=Counter)
    types: Counter[str] = field(default_factory=Counter)
    deliveries: list[tuple[float, int, int]] = field(default_factory=list)
    failures: int = 0  # the gateway it tries is gateways[failures % len(gateways)]

    @property
    def gateway(self) -> str:
        return self.gateways[self.failures % len(self.gateways)]


async def _ticket(client: httpx.AsyncClient, viewer: Viewer) -> str:
    for pause in (*BACKOFF_S, None):
        try:
            r = await client.post(f"{viewer.api}/v1/live/ticket", headers={"X-Forwarded-For": viewer.address})
            if r.status_code == 200:
                ticket: str = r.json()["ticket"]
                return ticket
            viewer.errors[f"ticket_{r.status_code}"] += 1
        except httpx.HTTPError as exc:
            viewer.errors[f"ticket_{type(exc).__name__}"] += 1
        if pause is None:
            break
        await asyncio.sleep(pause)
    raise RuntimeError("no ticket")


async def _watch(
    viewer: Viewer, client: httpx.AsyncClient, gate: asyncio.Semaphore, stop: asyncio.Event
) -> None:
    attempt = 0
    while not stop.is_set():
        try:
            async with gate:  # bounds the handshakes at once (the macOS listen queue holds 128)
                ticket = await _ticket(client, viewer)
                ws = await connect(
                    f"{viewer.gateway}/v1/live?ticket={ticket}",
                    compression=None,
                    max_size=2**20,
                    open_timeout=60,
                )
            attempt = 0
            async with ws:
                await ws.send(json.dumps({"type": "sub", "dropId": viewer.drop}))
                async for raw in ws:
                    if _apply(viewer, json.loads(raw)):  # a gap: ask for the state again (TDD §6.2)
                        await ws.send(json.dumps({"type": "sub", "dropId": viewer.drop}))
            if stop.is_set():
                return
            viewer.closes.append(ws.close_code or -1)
        except ConnectionClosed as exc:
            if stop.is_set():
                return
            viewer.closes.append(exc.rcvd.code if exc.rcvd is not None else -1)
        except Exception as exc:  # counted; the scenario fails the run on a viewer that never connected
            if stop.is_set():
                return
            viewer.errors[type(exc).__name__] += 1
        viewer.reconnects += 1
        viewer.failures += 1  # the next try goes to the next gateway, as the LB would send it
        await asyncio.sleep(BACKOFF_S[min(attempt, len(BACKOFF_S) - 1)])
        attempt += 1


def _apply(viewer: Viewer, message: dict[str, Any]) -> bool:
    """Applies one message; True when the viewer must send `sub` again (it missed a seq)."""
    kind = str(message.get("type"))
    resync = False
    viewer.types[kind] += 1
    if kind == "snapshot":
        viewer.last = max(viewer.last, int(message.get("seq", 0)))
        if viewer.connected_ms is None:
            viewer.connected_ms = now_ms()
        if message.get("status") in FINAL and viewer.end_ms is None:
            viewer.end_ms, viewer.end_seq = now_ms(), int(message.get("bidCount", viewer.last))
    elif kind == "bid":
        first, last = int(message.get("fromSeq", message["seq"])), int(message["seq"])
        if first > viewer.last + 1:  # a gap: the server is always right
            viewer.resyncs += 1
            resync = True
        if viewer.sampled:
            viewer.deliveries.append((now_ms(), first, last))
        viewer.last = max(viewer.last, last)
    elif kind == "closed" and viewer.end_ms is None:
        viewer.end_ms, viewer.end_seq = now_ms(), int(message.get("totalBids", viewer.last))
    return resync


async def run_sockets(config: dict[str, Any]) -> None:
    rng = random.Random(config.get("seed", 0))  # noqa: S311  # nosec B311 - pacing, not secrets
    drops, gateways, apis, pool = config["drops"], config["gateways"], config["apis"], config["addresses"]
    count, sample = int(config["count"]), int(config["sample"])
    viewers = [
        Viewer(
            drops[i % len(drops)],
            gateways[i % len(gateways) :] + gateways[: i % len(gateways)],
            apis[i % len(apis)],
            pool[i % len(pool)],
            i < sample,
        )
        for i in range(count)
    ]
    rng.shuffle(viewers)
    stop = asyncio.Event()
    gate = asyncio.Semaphore(int(config.get("handshakes", 20)))
    # few ticket connections per process: each client connection takes a local port (Scenario.ports_needed)
    limits = httpx.Limits(max_connections=10, max_keepalive_connections=10)
    async with httpx.AsyncClient(timeout=10, limits=limits) as client:
        tasks = [asyncio.create_task(_watch(v, client, gate, stop)) for v in viewers]
        deadline = time.monotonic() + float(config.get("connect_within_s", 300))
        connected = 0
        while connected < count and time.monotonic() < deadline:
            await asyncio.sleep(0.2)
            connected = sum(v.connected_ms is not None for v in viewers)
        _write(config["ready"], {"connected": sum(v.connected_ms is not None for v in viewers)})
        while not _exists(config["stop"]):  # noqa: ASYNC110 - the scenario writes it: nothing to await
            await asyncio.sleep(0.2)
        stop.set()
        for task in tasks:
            task.cancel()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=60)
    _write(
        config["out"],
        [
            {
                "drop": v.drop,
                "sampled": v.sampled,
                "connected": v.connected_ms is not None,
                "last": v.last,
                "end_ms": v.end_ms,
                "end_seq": v.end_seq,
                "closes": v.closes,
                "reconnects": v.reconnects,
                "resyncs": v.resyncs,
                "errors": dict(v.errors),
                "types": dict(v.types),
                "deliveries": v.deliveries,
            }
            for v in viewers
        ],
    )


# ------------------------------------------------------------------ bids
@dataclass
class Bidder:
    token: str
    next_bid: int = 1
    position: int = 0  # in the config's list: the result names bidders by it, never by token


def unsure(record: dict[str, Any]) -> bool:
    """The request may have committed: a 500 (contract 0.12.2: a COMMIT lost on the way), or an answer lost
    after the request left the client."""
    status = record["status"]
    return bool(status == 500 or (status == 0 and record.get("code") not in RETRYABLE_TRANSPORT))


async def _bid(
    client: httpx.AsyncClient,
    api: str,
    drop: str,
    bidder: Bidder,
    address: str,
    started: float,
    key: str,
) -> dict[str, Any]:
    sent = now_ms()
    record: dict[str, Any] = {
        "drop": drop,
        "t": (sent / 1000) - started,
        "at": sent / 1000,
        "n": bidder.next_bid,
        "key": key,  # the scenario matches each answer with what `bid_attempts` stored for it
    }
    try:
        r = await client.post(
            f"{api}/v1/drops/{drop}/bids",
            json={"expectedBidNumber": bidder.next_bid, "useFreeToken": False},
            headers={
                "Authorization": f"Bearer {bidder.token}",
                "Idempotency-Key": key,
                "X-Forwarded-For": address,
            },
        )
    except httpx.HTTPError as exc:
        record |= {"ms": round(now_ms() - sent, 2), "status": 0, "code": type(exc).__name__}
        return record
    record |= {"ms": round(now_ms() - sent, 2), "status": r.status_code}
    if r.status_code == 201:
        body = r.json()
        record |= {"bid": body["bidId"], "seq": body["seq"]}
    else:
        with contextlib.suppress(ValueError):
            record["code"] = r.json().get("code")
        record["retry_after"] = r.headers.get("retry-after")
        record["rid"] = r.headers.get("x-request-id")  # a 500 is matched with the API's log line by it
    return record


async def run_bids(config: dict[str, Any]) -> None:
    rng = random.Random(config.get("seed", 0))  # noqa: S311  # nosec B311 - pacing, not secrets
    apis, pool = config["apis"], config["addresses"]
    everyone: dict[str, list[Bidder]] = {
        drop: [Bidder(token, int(next_bid), i) for i, (token, next_bid) in enumerate(entries)]
        for drop, entries in config["bidders"].items()
    }
    idle = {drop: deque(b for b in bidders if b.next_bid <= 10) for drop, bidders in everyone.items()}
    drops = list(idle)
    offsets = poisson_offsets(float(config["rate"]), float(config["seconds"]), rng)
    records: list[dict[str, Any]] = []
    starved = shed = 0
    connections = int(config.get("connections", 400))
    in_flight = int(config.get("in_flight", connections))  # never more than the pool: nothing waits for it
    limits = httpx.Limits(max_connections=connections, max_keepalive_connections=connections)
    async with httpx.AsyncClient(timeout=float(config.get("timeout_s", 30)), limits=limits) as client:
        await _wait_until(float(config["start_at"]))
        started = time.time()
        pending: set[asyncio.Task[None]] = set()

        async def one(i: int, drop: str, bidder: Bidder) -> None:
            api, address = apis[i % len(apis)], pool[i % len(pool)]
            key = str(uuid.uuid4())
            record = await _bid(client, api, drop, bidder, address, started, key)
            records.append(record)
            maybe = unsure(record)
            give_up = time.monotonic() + UNSURE_BUDGET_S
            retries = 0
            while maybe and record["status"] not in (201, 409) and time.monotonic() < give_up:
                retries += 1  # it may have committed: the same key gets its stored answer, or a decision now
                await asyncio.sleep(min(float(record.get("retry_after") or 1), 5.0))
                record = await _bid(client, api, drop, bidder, address, started, key) | {"retry": retries}
                records.append(record)
            status, code = record["status"], record.get("code")
            if status == 201:
                bidder.next_bid += 1
            elif status == 409 and code in FINAL_409:
                return  # this bidder is done
            elif maybe and status != 409:
                bidder.next_bid = 11  # undecided, may have committed: its number is unknown, so it retires
                return
            elif status == 0 and code in RETRYABLE_TRANSPORT:
                pass  # nothing was sent: try this bidder again later
            elif status not in (409, 429, 503):
                return
            if bidder.next_bid <= 10:
                idle[drop].append(bidder)

        for i, offset in enumerate(offsets):
            delay = started + offset - time.time()
            if delay > 0:
                await asyncio.sleep(delay)
            drop = drops[i % len(drops)]
            if not idle[drop]:
                starved += 1
                continue
            if len(pending) >= in_flight:
                shed += 1  # the server is behind: an open-loop client would only queue this
                continue
            task = asyncio.create_task(one(i, drop, idle[drop].popleft()))
            pending.add(task)
            task.add_done_callback(pending.discard)
        if pending:
            await asyncio.wait(pending, timeout=60)
    _write(
        config["out"],
        {
            "records": records,
            "starved": starved,
            "shed": shed,
            "offered": len(offsets),
            "next": {drop: [b.next_bid for b in bidders] for drop, bidders in everyone.items()},
        },
    )


# ------------------------------------------------------------------ signups
async def _with_retries(send: Any, record: dict[str, Any], prefix: str) -> httpx.Response | None:
    for attempt in range(4):
        sent = now_ms()
        try:
            r: httpx.Response = await send()
        except httpx.HTTPError as exc:
            record.setdefault(f"{prefix}_errors", []).append(type(exc).__name__)
            return None
        record.setdefault(f"{prefix}_attempts", []).append(
            [r.status_code, round(now_ms() - sent, 2), r.headers.get("retry-after")]
        )
        if r.status_code in (429, 503) and r.headers.get("retry-after") and attempt < 3:
            await asyncio.sleep(min(float(r.headers["retry-after"]), 5.0))
            continue
        return r
    return None


async def _signup(
    client: httpx.AsyncClient, api: str, msisdn: str, address: str, version: str
) -> dict[str, Any]:
    record: dict[str, Any] = {"t": time.time()}
    forwarded = {"X-Forwarded-For": address}
    login = await _with_retries(
        lambda: client.post(
            f"{api}/v1/auth/telebirr", json={"authCode": f"test-{msisdn}"}, headers=forwarded
        ),
        record,
        "login",
    )
    if login is None or login.status_code != 200:
        return record
    auth = {"Authorization": f"Bearer {login.json()['accessToken']}", **forwarded}
    key = str(uuid.uuid4())
    await _with_retries(
        lambda: client.post(
            f"{api}/v1/me/consent",
            json={"version": version, "isAdult": True},
            headers={**auth, "Idempotency-Key": key},
        ),
        record,
        "consent",
    )
    return record


async def run_signups(config: dict[str, Any]) -> None:
    rng = random.Random(config.get("seed", 0))  # noqa: S311  # nosec B311 - pacing, not secrets
    apis, pool = config["apis"], config["addresses"]
    offsets = poisson_offsets(float(config["rate"]), float(config["seconds"]), rng)
    first = int(config["msisdn_first"])
    records: list[dict[str, Any]] = []
    limits = httpx.Limits(max_connections=200, max_keepalive_connections=200)
    async with httpx.AsyncClient(timeout=30, limits=limits) as client:
        await _wait_until(float(config["start_at"]))
        started = time.time()
        pending: set[asyncio.Task[None]] = set()

        async def one(i: int) -> None:
            msisdn = f"2519{first + i:08d}"
            records.append(
                await _signup(client, apis[i % len(apis)], msisdn, pool[i % len(pool)], config["version"])
            )

        for i, offset in enumerate(offsets):
            delay = started + offset - time.time()
            if delay > 0:
                await asyncio.sleep(delay)
            task = asyncio.create_task(one(i))
            pending.add(task)
            task.add_done_callback(pending.discard)
        if pending:
            await asyncio.wait(pending, timeout=120)
    _write(config["out"], {"records": records, "offered": len(offsets)})


MODES = {"sockets": run_sockets, "bids": run_bids, "signups": run_signups}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=sorted(MODES))
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text())
    try:
        import uvloop

        uvloop.run(MODES[args.mode](config))
    except ImportError:  # pragma: no cover - uvloop comes with uvicorn[standard]
        asyncio.run(MODES[args.mode](config))


if __name__ == "__main__":
    main()
