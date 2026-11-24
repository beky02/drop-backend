"""Verify a DROP drop's public bid log against its published terms. Standard library only, Python 3.8+.

    python verify_hash_chain.py log.csv --terms drop.json --final <published final hash>
    python verify_hash_chain.py log.csv --drop 0192f3a0-... --start 2026-12-01T17:00:00.000Z \\
        --ladder 200,300,500,800,1000,1500,2000,2500,3000,4000 \\
        --phases '[[0,300],[1200,180],[2100,60],[2700,30]]'

Get the CSV from `GET /v1/public/drops/{dropId}/log.csv` and the terms from `GET /v1/drops/{dropId}`: save
that body and pass `--terms drop.json`, or give `--drop` (`id`), `--start` (`startAt`), `--ladder`
(`ladderSantim` joined with commas: `200,300,…`) and `--phases` (`phases` as `[[fromS,resetS],…]`). Add
`--final <hash>`: the chain has no key, so only the published final hash (the drop's line in the daily root)
makes "OK" mean "this is the published log". Without it the tool says the result is not anchored.

The chain (TDD §8.1, contracts/README.md): fields joined with "|", UTF-8, sha256 in lowercase hex.
    hash_0 = sha256(dropId|startAt|ladderSantim|phases)
    hash_n = sha256(hash_{n-1}|dropId|seq|handle|bid_number|accepted_at)

Checked: the header; row 0 is the genesis and recomputes from the terms; seqs run 1..n in order; each
`prev_hash` is the previous row's hash; each hash recomputes; `accepted_at` never goes down; every field is in
its canonical form (a value the server couldn't have hashed is refused, not normalised); and two rules every
real log keeps: each handle's bids are numbered 1, 2, 3 … (at most 10), and no bid is before the start. Exit 0
and `OK <n> bids, final <hash>`; exit 1 and `FAIL row <k>: <reason>`; exit 2 for bad arguments.

This is a copy of the logic in `app/core/hashchain.py`, kept standalone so anyone can run it. The tests in
drop-backend compare the two on random inputs and run this file on `contracts/golden/hash_chain_cases.csv`
(whose last column is called `expected_hash`; its `#` first line is skipped).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

SEP = "|"
HANDLE_MAX_LEN = 64
MAX_BIDS = 10
HEADER = ("seq", "handle", "bid_number", "accepted_at", "prev_hash", "hash")
GOLDEN_HEADER = ("seq", "handle", "bid_number", "accepted_at", "prev_hash", "expected_hash")
ISO_MS = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")
HEX_256 = re.compile(r"[0-9a-f]{64}")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
POSITIVE = re.compile(r"[1-9][0-9]*")
BID_NUMBER = re.compile(r"[1-9][0-9]?")
TIME_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"  # strptime: fromisoformat reads a `Z` only from Python 3.11
MIN_PYTHON = (3, 8)


@dataclass(frozen=True)
class Terms:
    drop_id: str
    start_at: str
    ladder: tuple[int, ...]
    phases: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class Result:
    ok: bool
    bids: int
    final_hash: str | None
    row: int | None = None
    reason: str | None = None


def sha256_fields(fields: Sequence[str]) -> str:
    return hashlib.sha256(SEP.join(fields).encode("utf-8")).hexdigest()


def parse_time(value: str) -> datetime | None:
    """`YYYY-MM-DDTHH:MM:SS.mmmZ` as an aware UTC datetime, or None."""
    if not ISO_MS.fullmatch(value):
        return None
    try:
        return datetime.strptime(value, TIME_FORMAT).replace(tzinfo=timezone.utc)  # noqa: UP017 - 3.8
    except ValueError:
        return None


def is_iso_ms(value: str) -> bool:
    return parse_time(value) is not None


def is_canonical_handle(handle: str) -> bool:
    """1–64 characters, NFC, no `|`, no control/format/unassigned/private-use or separator characters."""
    if not 1 <= len(handle) <= HANDLE_MAX_LEN or SEP in handle:
        return False
    if unicodedata.normalize("NFC", handle) != handle:
        return False
    return not any(unicodedata.category(c)[0] in "CZ" for c in handle)


def h0(terms: Terms) -> str:
    ladder_csv = ",".join(str(f) for f in terms.ladder)
    phases_json = json.dumps([[f, r] for f, r in terms.phases], separators=(",", ":"))
    return sha256_fields([terms.drop_id, terms.start_at, ladder_csv, phases_json])


def hn(prev: str, drop_id: str, seq: int, handle: str, bid_number: int, accepted_at: str) -> str:
    return sha256_fields([prev, drop_id, str(seq), handle, str(bid_number), accepted_at])


def _int(value: object) -> int:
    if type(value) is not int:
        raise ValueError("expected an integer")
    return value


def parse_terms(drop: str, start: str, ladder: str, phases: str) -> Terms:
    """The published terms, checked. Raises ValueError with what is wrong."""
    drop_id = drop.strip().lower()  # B02: a dropId typed in upper case still names the drop
    if not UUID.fullmatch(drop_id):
        raise ValueError("--drop must be a hyphenated UUID")
    if not is_iso_ms(start):
        raise ValueError("--start must be YYYY-MM-DDTHH:MM:SS.mmmZ (the drop's startAt)")
    fees = ladder.split(",")
    if not 1 <= len(fees) <= MAX_BIDS or not all(POSITIVE.fullmatch(f) for f in fees):
        raise ValueError("--ladder must be 1-10 positive whole santim amounts, comma-separated")
    try:
        raw = json.loads(phases)
    except (ValueError, RecursionError):  # JSONDecodeError is a ValueError; so is a 5000-digit number
        raise ValueError("--phases must be JSON, e.g. [[0,300],[1200,180]]") from None
    if not isinstance(raw, list) or not raw:
        raise ValueError("--phases must be a non-empty list of [fromS,resetS] pairs")
    pairs: list[tuple[int, int]] = []
    for item in raw:
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError("--phases must be a non-empty list of [fromS,resetS] pairs")
        from_s, reset_s = _int(item[0]), _int(item[1])
        if reset_s < 1:
            raise ValueError("--phases: every resetS must be at least 1")
        pairs.append((from_s, reset_s))
    return Terms(drop_id, start, tuple(int(f) for f in fees), tuple(pairs))


def terms_from_detail(path: str) -> Terms:
    """The terms from a saved `GET /v1/drops/{dropId}` body (`id`, `startAt`, `ladderSantim`, `phases`)."""
    try:
        with open(path, encoding="utf-8") as f:
            detail = json.load(f)
        ladder = ",".join(str(_int(fee)) for fee in detail["ladderSantim"])
        phases = json.dumps([[_int(p["fromS"]), _int(p["resetS"])] for p in detail["phases"]])
        return parse_terms(str(detail["id"]), str(detail["startAt"]), ladder, phases)
    except (OSError, ValueError, RecursionError, TypeError, KeyError) as exc:
        raise ValueError(
            f"--terms must be a saved GET /v1/drops/{{dropId}} body ({type(exc).__name__})"
        ) from None


def read_rows(path: str) -> list[list[str]]:
    with open(path, encoding="utf-8", newline="") as f:
        lines = f.read().splitlines(keepends=True)
    if lines and lines[0].startswith("#"):  # the golden file's parameter line
        lines = lines[1:]
    return list(csv.reader(lines))


def _fail(row: int, reason: str, bids: int) -> Result:
    return Result(False, bids, None, row, reason)


def verify(rows: list[list[str]], terms: Terms) -> Result:
    """The whole log against the terms; the first failure is reported (row 0 = the genesis)."""
    if not rows or tuple(rows[0]) not in (HEADER, GOLDEN_HEADER):
        return _fail(0, f"the header must be {','.join(HEADER)}", 0)
    body = rows[1:]
    if not body:
        return _fail(0, "no genesis row: the drop hasn't started", 0)
    bids = len(body) - 1
    genesis = body[0]
    if len(genesis) != len(HEADER) or genesis[:5] != ["0", "", "", "", ""]:
        return _fail(0, "row 0 must be the genesis: 0,,,,,<hash>", bids)
    expected = h0(terms)
    if genesis[5] != expected:
        return _fail(0, "the genesis hash doesn't match the drop's terms", bids)
    start = parse_time(terms.start_at)
    prev, prev_at = expected, None
    per_handle: dict[str, int] = {}
    for n, row in enumerate(body[1:], start=1):
        if len(row) != len(HEADER):
            return _fail(n, f"expected {len(HEADER)} fields, got {len(row)}", bids)
        seq, handle, bid_number, accepted_at, prev_hash, digest = row
        if seq != str(n):
            return _fail(n, f"seq {seq!r} where {n} was expected", bids)
        if prev_hash != prev:
            return _fail(n, "prev_hash isn't the previous row's hash", bids)
        if not is_canonical_handle(handle):
            return _fail(n, "the handle isn't canonical", bids)
        if not BID_NUMBER.fullmatch(bid_number) or int(bid_number) > MAX_BIDS:
            return _fail(n, "bid_number must be 1-10", bids)
        if not is_iso_ms(accepted_at):
            return _fail(n, "accepted_at must be YYYY-MM-DDTHH:MM:SS.mmmZ", bids)
        if not HEX_256.fullmatch(digest) or digest != hn(
            prev, terms.drop_id, n, handle, int(bid_number), accepted_at
        ):
            return _fail(n, "the hash doesn't recompute", bids)
        per_handle[handle] = per_handle.get(handle, 0) + 1
        if int(bid_number) != per_handle[handle]:
            return _fail(
                n, "bid_number isn't this handle's next one (each bids 1, 2, 3 ... at most 10)", bids
            )
        at = parse_time(accepted_at)
        if at is None or start is None or at < start:
            return _fail(n, "accepted_at is before the drop's start", bids)
        if prev_at is not None and at < prev_at:
            return _fail(n, "accepted_at is earlier than the previous bid's", bids)
        prev, prev_at = digest, at
    return Result(True, bids, prev)


NOT_ANCHORED = (
    "(not anchored: anyone can build a chain from the genesis; compare this final hash with the drop's "
    "finalHash in GET /v1/public/hash/daily/{date}, or pass --final)"
)


def main(argv: Sequence[str] | None = None) -> int:
    if sys.version_info < MIN_PYTHON:
        print("verify_hash_chain.py needs Python 3.8 or later", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(description="Verify a DROP public bid log (log.csv) against its terms.")
    parser.add_argument("log", help="the drop's log.csv")
    parser.add_argument("--terms", help="a saved GET /v1/drops/{dropId} body, instead of the next four")
    parser.add_argument("--drop", help="dropId")
    parser.add_argument("--start", help="startAt, e.g. 2026-12-01T17:00:00.000Z")
    parser.add_argument("--ladder", help="ladderSantim, comma-separated, e.g. 200,300,500")
    parser.add_argument("--phases", help="phases as JSON [[fromS,resetS],...]")
    parser.add_argument("--final", help="the published final hash to compare the head with")
    args = parser.parse_args(argv)
    given = [args.drop, args.start, args.ladder, args.phases]
    try:
        if args.terms is not None:
            if any(v is not None for v in given):
                raise ValueError("give --terms or --drop/--start/--ladder/--phases, not both")
            terms = terms_from_detail(args.terms)
        elif any(v is None for v in given):
            raise ValueError("give --terms, or all of --drop, --start, --ladder and --phases")
        else:
            terms = parse_terms(args.drop, args.start, args.ladder, args.phases)
    except ValueError as exc:
        print(f"bad arguments: {exc}", file=sys.stderr)
        return 2
    try:
        rows = read_rows(args.log)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        print(f"FAIL row 0: can't read the log ({type(exc).__name__})")
        return 1
    result = verify(rows, terms)
    if result.ok and args.final is not None and args.final != result.final_hash:
        result = _fail(result.bids, "the head isn't the published final hash", result.bids)
    if not result.ok:
        print(f"FAIL row {result.row}: {result.reason}")
        return 1
    anchor = "" if args.final is not None else " " + NOT_ANCHORED
    print(f"OK {result.bids} bids, final {result.final_hash}{anchor}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
