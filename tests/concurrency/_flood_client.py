"""B13: keeps N webhook requests in flight against an API process, from its own process and event loop.

    python tests/concurrency/_flood_client.py <url> <body file> <in flight> <seconds>

Prints `ready` once the first requests are out. A line `mark` on stdin marks the moment the honest bid was
answered: the client counts the answers that came after it, so the test knows the flood was still running then
without comparing clocks across processes (B13a M5). At the end it prints
`{"answers": {<status or error type>: n}, "after_mark": n}`. Run by `test_b09d_flood.py` only (`make perf`);
`flood_problems` is what that test asserts about the flood.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

import httpx

MIN_ANSWERS: Final = 100  # B13 saw 905-1,050 replays and as many forged answers in a 6 s flood


def flood_problems(kind: str, flood: Mapping[str, Any]) -> list[str]:
    """Why this isn't the flood it claims to be (empty: it is). B13a M5: a replay of a finished message is
    answered 200, a forged body 4xx, every request gets an answer, and the flood outlives the bid."""
    if kind not in ("replay", "forged"):
        raise ValueError(f"unknown flood kind {kind!r}")
    answers = {str(key): int(n) for key, n in dict(flood.get("answers", {})).items()}
    codes = {key: n for key, n in answers.items() if key.isdigit()}
    problems = []
    if errors := {key: n for key, n in answers.items() if not key.isdigit()}:
        problems.append(f"transport errors: {errors}")
    if kind == "replay" and set(codes) - {"200"}:
        problems.append(f"a replay is answered only 200, got {codes}")
    if kind == "forged" and any(not 400 <= int(code) < 500 for code in codes):
        problems.append(f"a forged body is answered only 4xx, got {codes}")
    if (total := sum(codes.values())) < MIN_ANSWERS:
        problems.append(f"{total} answers, under {MIN_ANSWERS}: not a flood")
    if not flood.get("after_mark"):
        problems.append("the flood had stopped before the bid was answered")
    return problems


async def flood(url: str, body: bytes, in_flight: int, seconds: float) -> dict[str, Any]:
    answers: Counter[str] = Counter()
    after_mark = 0
    marked = asyncio.Event()
    until = time.monotonic() + seconds
    limits = httpx.Limits(max_connections=in_flight, max_keepalive_connections=in_flight)

    async def watch_stdin() -> None:
        while line := await asyncio.to_thread(sys.stdin.readline):  # "" once the test closes stdin
            if line.strip() == "mark":
                marked.set()

    async with httpx.AsyncClient(limits=limits, timeout=10) as client:

        async def one() -> None:
            nonlocal after_mark
            while time.monotonic() < until:
                try:
                    answer = await client.post(
                        url, content=body, headers={"content-type": "application/json"}
                    )
                    answers[str(answer.status_code)] += 1
                except httpx.HTTPError as exc:
                    answers[type(exc).__name__] += 1
                if marked.is_set():
                    after_mark += 1

        watcher = asyncio.create_task(watch_stdin())
        workers = [asyncio.create_task(one()) for _ in range(in_flight)]
        await asyncio.sleep(0.2)
        sys.stdout.write("ready\n")
        sys.stdout.flush()
        await asyncio.gather(*workers)
        watcher.cancel()  # its thread ends when the test closes stdin
    return {"answers": dict(answers), "after_mark": after_mark}


def main() -> None:
    url, body_path, in_flight, seconds = sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4])
    result = asyncio.run(flood(url, Path(body_path).read_bytes(), in_flight, seconds))
    sys.stdout.write(json.dumps(result) + "\n")


if __name__ == "__main__":
    main()
