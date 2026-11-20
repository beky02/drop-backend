"""Per-drop fairness hash chain (TDD §8.1), canonical form as in contracts/golden/hash_chain_cases.csv.

    hash_0 = sha256(drop_id | start_at | ladder_santim_csv | phases_json)
    hash_n = sha256(hash_{n-1} | drop_id | seq | handle | bid_number | accepted_at)

Fields are joined with "|" and UTF-8 encoded; times are `YYYY-MM-DDTHH:MM:SS.mmmZ` (UTC, milliseconds
floored); hashes are lowercase hex (`drops.last_bid_hash` is bytea — callers convert). Inputs that would
make the canonical form ambiguous or unreproducible by the public verifier are rejected.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Final

from app.core.clock import Phase, require_aware
from app.core.fees import MAX_BIDS
from app.core.money import Santim

SEP: Final = "|"
_ISO_MS: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")
_HEX_256: Final = re.compile(r"[0-9a-f]{64}")
_UUID: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def iso_ms(dt: datetime) -> str:
    """Aware datetime → `2026-12-01T17:00:12.345Z` (UTC, microseconds floored to milliseconds)."""
    require_aware(dt)
    u = dt.astimezone(UTC)
    return (
        f"{u.year:04d}-{u.month:02d}-{u.day:02d}T{u.hour:02d}:{u.minute:02d}:{u.second:02d}"
        f".{u.microsecond // 1000:03d}Z"
    )


def _check_iso(value: str, name: str) -> None:
    if not _ISO_MS.fullmatch(value):
        raise ValueError(f"{name} must be ISO 8601 UTC with milliseconds, e.g. 2026-12-01T17:00:12.345Z")
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{name} is not a real ISO date-time") from None


def _check_drop_id(drop_id: str) -> None:
    if not _UUID.fullmatch(drop_id):
        raise ValueError("drop_id must be a lowercase hyphenated UUID")


def _sha256(fields: Sequence[str]) -> str:
    return hashlib.sha256(SEP.join(fields).encode("utf-8")).hexdigest()


def h0(drop_id: str, start_at_iso: str, ladder_santim: Sequence[Santim], phases: Sequence[Phase]) -> str:
    """Genesis hash: commits to the drop's published rules before the first bid."""
    _check_drop_id(drop_id)
    _check_iso(start_at_iso, "start_at_iso")
    ladder_csv = ",".join(str(f) for f in ladder_santim)
    phases_json = json.dumps([[p.from_s, p.reset_s] for p in phases], separators=(",", ":"))
    return _sha256([drop_id, start_at_iso, ladder_csv, phases_json])


def hn(prev: str, drop_id: str, seq: int, handle: str, bid_number: int, accepted_at_iso: str) -> str:
    """Hash of accepted bid `seq`, chained to `prev`."""
    if not _HEX_256.fullmatch(prev):
        raise ValueError("prev must be 64 lowercase hex characters")
    _check_drop_id(drop_id)
    if seq < 1:
        raise ValueError("seq must be >= 1")
    if not handle or SEP in handle:
        raise ValueError(f"handle must be non-empty and must not contain {SEP!r}")
    if not 1 <= bid_number <= MAX_BIDS:
        raise ValueError(f"bid_number must be 1..{MAX_BIDS}")
    _check_iso(accepted_at_iso, "accepted_at_iso")
    return _sha256([prev, drop_id, str(seq), handle, str(bid_number), accepted_at_iso])
