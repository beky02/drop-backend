"""Per-drop fairness hash chain (TDD §8.1), canonical form as in contracts/golden/hash_chain_cases.csv.

    hash_0 = sha256(drop_id | start_at | ladder_santim_csv | phases_json)
    hash_n = sha256(hash_{n-1} | drop_id | seq | handle | bid_number | accepted_at)

Fields are joined with "|" and UTF-8 encoded; `phases_json` is `[[from_s,reset_s],…]` with no spaces;
times are `YYYY-MM-DDTHH:MM:SS.mmmZ` (UTC, milliseconds floored, i.e. `iso_ms`); hashes are lowercase hex
(`drops.last_bid_hash` is bytea — callers convert, never concatenate raw bytes). Every input that would
make the canonical form ambiguous, or that the public verifier couldn't reproduce from the log CSV, is
rejected. h0 covers the ladder and phases, not the entry fee or the safety stop (plan C9).
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from app.core.clock import Phase, require_aware, require_phases
from app.core.fees import MAX_BIDS, require_ladder
from app.core.money import Santim, require_int

SEP: Final = "|"
HANDLE_MAX_LEN: Final = 64
_ISO_MS: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")
_HEX_256: Final = re.compile(r"[0-9a-f]{64}")
_UUID: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def iso_ms(dt: datetime) -> str:
    """Aware datetime → `2026-12-01T17:00:12.345Z` (UTC, microseconds floored to milliseconds)."""
    require_aware(dt)
    try:
        u = dt.astimezone(UTC)
    except OverflowError:
        raise ValueError("datetime is out of range") from None
    return (
        f"{u.year:04d}-{u.month:02d}-{u.day:02d}T{u.hour:02d}:{u.minute:02d}:{u.second:02d}"
        f".{u.microsecond // 1000:03d}Z"
    )


def is_canonical_handle(handle: str) -> bool:
    """A handle that hashes to the same bytes wherever it is re-typed or re-read.

    1–64 characters, already NFC-normalised, no `|`, and no control, format (BOM, zero-width,
    bidi overrides), unassigned, private-use or whitespace/separator characters. B04 must create handles
    that pass this (and may be stricter); the log CSV must publish them unchanged.
    """
    if type(handle) is not str or not 1 <= len(handle) <= HANDLE_MAX_LEN or SEP in handle:
        return False
    if unicodedata.normalize("NFC", handle) != handle:
        return False
    return not any(unicodedata.category(c)[0] in "CZ" for c in handle)


def _check_iso(value: str, name: str) -> None:
    if type(value) is not str or not _ISO_MS.fullmatch(value):
        raise ValueError(f"{name} must be ISO 8601 UTC with milliseconds, e.g. 2026-12-01T17:00:12.345Z")
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{name} is not a real ISO date-time") from None


def _check_drop_id(drop_id: str) -> None:
    if type(drop_id) is not str or not _UUID.fullmatch(drop_id):
        raise ValueError("drop_id must be a lowercase hyphenated UUID")


def _sha256(fields: Sequence[str]) -> str:
    return hashlib.sha256(SEP.join(fields).encode("utf-8")).hexdigest()


def h0(drop_id: str, start_at_iso: str, ladder_santim: Sequence[Santim], phases: Sequence[Phase]) -> str:
    """Genesis hash: commits to the drop id, start time, fee ladder and timer phases before the first bid."""
    _check_drop_id(drop_id)
    _check_iso(start_at_iso, "start_at_iso")
    require_ladder(ladder_santim)
    require_phases(phases)
    ladder_csv = ",".join(str(f) for f in ladder_santim)
    phases_json = json.dumps([[p.from_s, p.reset_s] for p in phases], separators=(",", ":"))
    return _sha256([drop_id, start_at_iso, ladder_csv, phases_json])


def hn(prev: str, drop_id: str, seq: int, handle: str, bid_number: int, accepted_at_iso: str) -> str:
    """Hash of accepted bid `seq`, chained to `prev`."""
    if type(prev) is not str or not _HEX_256.fullmatch(prev):
        raise ValueError("prev must be 64 lowercase hex characters")
    _check_drop_id(drop_id)
    if require_int(seq, "seq") < 1:
        raise ValueError("seq must be >= 1")
    if not is_canonical_handle(handle):
        raise ValueError("handle is not canonical (see is_canonical_handle)")
    if not 1 <= require_int(bid_number, "bid_number") <= MAX_BIDS:
        raise ValueError(f"bid_number must be 1..{MAX_BIDS}")
    _check_iso(accepted_at_iso, "accepted_at_iso")
    return _sha256([prev, drop_id, str(seq), handle, str(bid_number), accepted_at_iso])


# ---------------------------------------------------------------- B11: whole chains and the daily root
EMPTY_DAY_ROOT: Final = hashlib.sha256(b"").hexdigest()


@dataclass(frozen=True, slots=True)
class ChainRow:
    """One accepted bid as the public log shows it (`log.csv`, `PublicBid`)."""

    seq: int
    handle: str
    bid_number: int
    accepted_at: str
    prev_hash: str
    hash: str


@dataclass(frozen=True, slots=True)
class ChainCheck:
    """`ok` with the chain's head (`final_hash`: the last hash, or the genesis without bids), or the first row
    that fails (`bad_seq`: 0 = the genesis, n = the n-th bid in the given order) and why."""

    ok: bool
    final_hash: str | None
    bad_seq: int | None
    reason: str | None


def _fail(seq: int, reason: str) -> ChainCheck:
    return ChainCheck(False, None, seq, reason)


def verify_chain(
    *,
    drop_id: str,
    start_at_iso: str,
    ladder_santim: Sequence[Santim],
    phases: Sequence[Phase],
    genesis_hash: str,
    rows: Sequence[ChainRow],
) -> ChainCheck:
    """A drop's chain from its frozen terms (TDD §8.1): the genesis recomputes from the terms, the seqs run
    1..n in order, each `prev_hash` is the previous hash, each hash recomputes, each handle's bids are
    numbered 1, 2, 3 … (at most 10: `hn` checks 1..10), no bid is before the start, and
    `accepted_at` never goes down (B15: equal times are fine). The first failure is reported; the standalone
    `tools/verify_hash_chain.py` applies the same rules to the CSV."""
    try:
        expected_genesis = h0(drop_id, start_at_iso, ladder_santim, phases)
    except (TypeError, ValueError) as exc:
        return _fail(0, f"terms are not canonical: {exc}")
    if genesis_hash != expected_genesis:
        return _fail(0, "genesis hash doesn't match the drop's terms")
    start = datetime.fromisoformat(start_at_iso)
    prev, prev_at = expected_genesis, None
    per_handle: dict[str, int] = {}
    for index, row in enumerate(rows, start=1):
        if row.seq != index:
            return _fail(index, f"seq {row.seq} where {index} was expected")
        if row.prev_hash != prev:
            return _fail(index, "prev_hash isn't the previous row's hash")
        try:
            recomputed = hn(prev, drop_id, row.seq, row.handle, row.bid_number, row.accepted_at)
        except (TypeError, ValueError) as exc:
            return _fail(index, f"invalid row: {exc}")
        if row.hash != recomputed:
            return _fail(index, "hash doesn't recompute")
        per_handle[row.handle] = per_handle.get(row.handle, 0) + 1
        if row.bid_number != per_handle[row.handle]:
            return _fail(index, "bid_number isn't this handle's next one (each bids 1, 2, 3 … at most 10)")
        at = datetime.fromisoformat(row.accepted_at)
        if at < start:
            return _fail(index, "accepted_at is before the drop's start")
        if prev_at is not None and at < prev_at:
            return _fail(index, "accepted_at is earlier than the previous bid's")
        prev, prev_at = recomputed, at
    return ChainCheck(True, prev, None, None)


def daily_root(final_hashes: Iterable[str]) -> str:
    """The day's root (contracts/README.md): sha256 of the final hashes, lowercase hex, sorted ascending and
    joined with `|`, UTF-8. A day without drops is `EMPTY_DAY_ROOT`. Refuses anything a verifier couldn't
    reproduce (upper case, wrong length, duplicates) rather than normalising it."""
    if isinstance(final_hashes, str | bytes):
        raise TypeError("final_hashes must be a collection of hex strings, not one string")
    hashes = list(final_hashes)
    for h in hashes:
        if type(h) is not str or not _HEX_256.fullmatch(h):
            raise ValueError("a final hash must be 64 lowercase hex characters")
    if len(set(hashes)) != len(hashes):
        raise ValueError("a final hash appears twice (a drop is in one root once)")
    return hashlib.sha256(SEP.join(sorted(hashes)).encode("utf-8")).hexdigest()
