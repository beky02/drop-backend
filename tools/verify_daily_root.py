#!/usr/bin/env python3
"""Verify a DROP daily root. Standard library only: no DROP code needed.

    curl -s https://api.drop.et/v1/public/hash/daily/2026-12-01 > root.json
    python verify_daily_root.py root.json

The root (contracts/README.md): sha256 of the day's final hashes (lowercase hex) sorted ascending and joined
with "|", UTF-8, in lowercase hex; a day without drops is sha256 of the empty string. Each drop's `finalHash`
is the last row of its `log.csv` (check that with verify_hash_chain.py). Exit 0 and
`OK <n> drops, root <hash>`; exit 1 and `FAIL: <reason>`.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Sequence
from datetime import date

HEX_256 = re.compile(r"[0-9a-f]{64}")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def daily_root(final_hashes: Sequence[str]) -> str:
    return hashlib.sha256("|".join(sorted(final_hashes)).encode("utf-8")).hexdigest()


def check(body: object) -> tuple[bool, str]:
    """(ok, message) for a parsed `GET /public/hash/daily/{date}` body."""
    if not isinstance(body, dict):
        return False, "the file isn't a daily root object"
    day, root, drops = body.get("date"), body.get("rootHash"), body.get("drops")
    if not isinstance(day, str) or not DAY.fullmatch(day):
        return False, "date must be YYYY-MM-DD"
    try:
        date.fromisoformat(day)
    except ValueError:
        return False, "date isn't a real day"
    if not isinstance(root, str) or not HEX_256.fullmatch(root):
        return False, "rootHash must be 64 lowercase hex characters"
    if not isinstance(drops, list):
        return False, "drops must be a list"
    hashes: list[str] = []
    for item in drops:
        final = item.get("finalHash") if isinstance(item, dict) else None
        if not isinstance(final, str) or not HEX_256.fullmatch(final):
            return False, "every drop needs a finalHash of 64 lowercase hex characters"
        hashes.append(final)
    if len(set(hashes)) != len(hashes):
        return False, "a final hash appears twice"
    if daily_root(hashes) != root:
        return False, "rootHash doesn't recompute from the drops' final hashes"
    return True, f"OK {len(hashes)} drops, root {root}"


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: verify_daily_root.py root.json", file=sys.stderr)
        return 2
    try:
        with open(args[0], encoding="utf-8") as f:
            body = json.load(f)
    # JSONDecodeError, UnicodeDecodeError and a 5000-digit number are ValueErrors; deep nesting recurses
    except (OSError, ValueError, RecursionError) as exc:
        print(f"FAIL: can't read the file ({type(exc).__name__})")
        return 1
    ok, message = check(body)
    print(message if ok else f"FAIL: {message}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
