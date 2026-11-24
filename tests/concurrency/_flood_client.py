"""B13: keeps N webhook requests in flight against an API process, from its own process and event loop.

    python tests/concurrency/_flood_client.py <url> <body file> <in flight> <seconds>

Prints `ready` once the first requests are out, then a JSON object of answers by status (or error type).
Run by `test_b09d_flood.py` only (`make perf`).
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx

MIN_ANSWERS = 0  # B13a stub


def flood_problems(kind: str, flood: dict[str, Any]) -> list[str]:  # B13a stub: built next
    raise NotImplementedError


async def flood(url: str, body: bytes, in_flight: int, seconds: float) -> Counter[str]:
    answers: Counter[str] = Counter()
    until = time.monotonic() + seconds
    limits = httpx.Limits(max_connections=in_flight, max_keepalive_connections=in_flight)
    async with httpx.AsyncClient(limits=limits, timeout=10) as client:

        async def one() -> None:
            while time.monotonic() < until:
                try:
                    answer = await client.post(
                        url, content=body, headers={"content-type": "application/json"}
                    )
                    answers[str(answer.status_code)] += 1
                except httpx.HTTPError as exc:
                    answers[type(exc).__name__] += 1

        workers = [asyncio.create_task(one()) for _ in range(in_flight)]
        await asyncio.sleep(0.2)
        sys.stdout.write("ready\n")
        sys.stdout.flush()
        await asyncio.gather(*workers)
    return answers


def main() -> None:
    url, body_path, in_flight, seconds = sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4])
    answers = asyncio.run(flood(url, Path(body_path).read_bytes(), in_flight, seconds))
    sys.stdout.write(json.dumps(dict(answers)) + "\n")


if __name__ == "__main__":
    main()
