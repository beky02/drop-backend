"""The load client of the gateway fan-out test (B08 criterion 3), run as its own process:

    python -m tests.concurrency._ws_load_client --url ws://127.0.0.1:P/v1/live --tickets FILE --drop ID
    --ready FILE --stop FILE --out FILE

It opens one socket per ticket in `--tickets` (one per line, at most `--handshakes` connecting at once: the
macOS listen queue holds 128), sends `sub` and waits for each snapshot, then writes `--ready` (how many are
connected, their connect + snapshot times). Until `--stop` appears it records every `bid` message as (receive
time in host ms, fromSeq, seq). Then it writes `--out`: per socket the records, the snapshot seq, the close
code if it was closed, and how many messages of each type it got. Receive times are `time.time()`, the same
host clock the test converts commit times to.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed


class Socket:
    def __init__(self) -> None:
        self.bids: list[tuple[float, int, int]] = []
        self.snapshot_seq: int | None = None
        self.connect_ms: float | None = None
        self.close_code: int | None = None
        self.error: str | None = None
        self.types: Counter[str] = Counter()


async def run_socket(
    url: str,
    ticket: str,
    drop: str,
    sock: Socket,
    gate: asyncio.Semaphore,
    opened: list[Any],
    stop: asyncio.Event,
) -> None:
    started = time.monotonic()
    try:
        async with gate:
            ws = await connect(f"{url}?ticket={ticket}", compression=None, max_size=2**20, open_timeout=120)
            opened.append(ws)
            await ws.send(json.dumps({"type": "sub", "dropId": drop}))
            first = json.loads(await asyncio.wait_for(ws.recv(), timeout=120))
            sock.types[first["type"]] += 1
            if first["type"] != "snapshot":
                sock.error = f"first message {first['type']}"
                return
            sock.snapshot_seq = int(first["seq"])
            sock.connect_ms = (time.monotonic() - started) * 1000
        async for raw in ws:  # ends when the test stops (this process closes every socket)
            now = time.time() * 1000
            message = json.loads(raw)
            kind = message["type"]
            sock.types[kind] += 1
            if kind == "bid":
                sock.bids.append((now, int(message.get("fromSeq", message["seq"])), int(message["seq"])))
        if not stop.is_set():
            sock.close_code = ws.close_code
    except ConnectionClosed as exc:
        if not stop.is_set():
            sock.close_code = exc.rcvd.code if exc.rcvd is not None else -1
    except Exception as exc:  # recorded, the test fails on it
        sock.error = type(exc).__name__


def _read(path: str) -> str:
    return Path(path).read_text()


def _write(path: str, data: Any) -> None:
    Path(path).write_text(json.dumps(data))


def _exists(path: str) -> bool:
    return Path(path).exists()


async def main(args: argparse.Namespace) -> None:
    tickets = [t for t in _read(args.tickets).split() if t]
    sockets = [Socket() for _ in tickets]
    gate = asyncio.Semaphore(args.handshakes)
    stop = asyncio.Event()
    opened: list[Any] = []
    tasks = [
        asyncio.create_task(run_socket(args.url, t, args.drop, s, gate, opened, stop))
        for t, s in zip(tickets, sockets, strict=True)
    ]
    deadline = time.monotonic() + 180
    while not all(s.snapshot_seq is not None or s.error or s.close_code for s in sockets):
        if time.monotonic() > deadline:
            break
        await asyncio.sleep(0.1)
    ready = {
        "connected": sum(1 for s in sockets if s.snapshot_seq is not None),
        "failed": sum(1 for s in sockets if s.error or s.close_code),
        "connect_ms": [s.connect_ms for s in sockets if s.connect_ms is not None],
    }
    _write(args.ready, ready)
    while not _exists(args.stop):  # noqa: ASYNC110 - another process writes this file: nothing to await
        await asyncio.sleep(0.1)
    stop.set()
    with contextlib.suppress(Exception):
        await asyncio.wait_for(asyncio.gather(*(ws.close() for ws in opened), return_exceptions=True), 30)
    await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=60)
    out = [
        {
            "bids": s.bids,
            "snapshot_seq": s.snapshot_seq,
            "close_code": s.close_code,
            "error": s.error,
            "types": dict(s.types),
        }
        for s in sockets
    ]
    _write(args.out, out)


def parse() -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True)
    p.add_argument("--tickets", required=True)
    p.add_argument("--drop", required=True)
    p.add_argument("--ready", required=True)
    p.add_argument("--stop", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--handshakes", type=int, default=20)
    return p.parse_args()


if __name__ == "__main__":
    try:
        import uvloop

        uvloop.run(main(parse()))
    except ImportError:  # pragma: no cover - uvloop comes with uvicorn[standard]
        asyncio.run(main(parse()))
