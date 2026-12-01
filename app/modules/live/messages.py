"""The live protocol's small pieces (`contracts/ws-events.schema.json`; B08 plan §3.2, §3.6, D11, D15).

- Client messages: `sub {dropId}`, `unsub {dropId}`, `ping {t0}`. `sub` and `unsub` must match the schema
  exactly (else ignored); a `ping` is always answered, echoing `t0` only if it is a finite number (B01).
- Server messages built here: `pong`, `error`, and `serverTime` added to everything else.
- The phone-mask guard: every `phoneMask` / `leaderPhoneMask` that goes out is a mask (`+251 9•• ••• •NN`) or
  null. Anything else becomes null, and the log line names the message type only (rule 11).
- Close codes (the schema's root description).
"""

from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass
from typing import Any, Final

from app.shared.logging import get_logger

log = get_logger(__name__)

MAX_MESSAGE_BYTES: Final = 4096

# Close codes (ws-events.schema.json, B08 plan §3.6)
CLOSE_TICKET: Final = 4401  # no valid ticket, or the session ended: get a new ticket
CLOSE_REPLACED: Final = 4409  # the same user's newer connection replaced this one
CLOSE_POLICY: Final = 1008  # too many messages
CLOSE_TOO_BIG: Final = 1009  # a message over MAX_MESSAGE_BYTES
CLOSE_TRY_AGAIN: Final = 1013  # feed lost, server full, client too slow, Redis failed at connect

LIFECYCLE_TYPES: Final = frozenset(
    {"started", "phase.soon", "paused", "resumed", "closed", "cancelled", "postponed"}
)
DROP_CHANNEL_TYPES: Final = LIFECYCLE_TYPES | {"bid", "registered"}
LOBBY: Final = "lobby"
LOBBY_TICK: Final = "lobby.tick"

# What each kind of subscription takes after its first answer (B21a, ADR-019 §3; the WS root description): a
# player's room gets everything; a lobby (a LIVE or PAUSED drop the user isn't in) the clock only; a SCHEDULED
# drop the user isn't in its lifecycle messages until it starts.
ROOM_TYPES: Final = DROP_CHANNEL_TYPES | {"you"}
LOBBY_TYPES: Final = LIFECYCLE_TYPES | {LOBBY_TICK}
WAITING_TYPES: Final = frozenset({"started", "cancelled", "postponed"})

ERROR_NOT_FOUND: Final = "NOT_FOUND"
ERROR_TOO_MANY_SUBSCRIPTIONS: Final = "TOO_MANY_SUBSCRIPTIONS"

PHONE_MASK: Final = re.compile(r"\+251 [79]•• ••• •[0-9]{2}")
_UUID: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


# ------------------------------------------------------------------ client → server
@dataclass(frozen=True, slots=True)
class Sub:
    drop_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class Unsub:
    drop_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class Ping:
    t0: float


ClientMessage = Sub | Unsub | Ping


def _drop_id(value: object) -> uuid.UUID | None:
    if isinstance(value, str) and _UUID.fullmatch(value.lower()) is not None:
        return uuid.UUID(value)
    return None


def _t0(value: object) -> float:
    """Echo the client's t0 only if it is a finite number (NaN/Infinity aren't valid JSON). An integer too big
    for a float (`math.isfinite` raises OverflowError on it) is echoed as 0 too (contract review)."""
    if not isinstance(value, int | float) or isinstance(value, bool):
        return 0
    try:
        return value if math.isfinite(value) else 0
    except OverflowError:
        return 0


def parse_client(raw: str) -> ClientMessage | None:
    """A client message, or None for anything else (ignored, as B01 does)."""
    try:
        msg = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(msg, dict):
        return None
    kind = msg.get("type")
    if kind == "ping":
        return Ping(_t0(msg.get("t0", 0)))
    if kind in ("sub", "unsub") and set(msg) == {"type", "dropId"}:
        drop_id = _drop_id(msg["dropId"])
        if drop_id is not None:
            return Sub(drop_id) if kind == "sub" else Unsub(drop_id)
    return None


# ------------------------------------------------------------------ server → client
def dumps(message: dict[str, Any]) -> str:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":"))


def pong(t0: float, server_time: str) -> dict[str, Any]:
    return {"type": "pong", "t0": t0, "serverTime": server_time}


def error(code: str, drop_id: uuid.UUID, server_time: str) -> dict[str, Any]:
    return {"type": "error", "code": code, "dropId": str(drop_id), "serverTime": server_time}


def stamped(payload: dict[str, Any], server_time: str) -> dict[str, Any]:
    """An outbox payload as it goes to clients: unchanged, plus `serverTime` (B05–B07 hand-offs)."""
    return {**payload, "serverTime": server_time}


def _mask(value: object, kind: str) -> object:
    if value is None or (isinstance(value, str) and PHONE_MASK.fullmatch(value) is not None):
        return value
    log.error("live_bad_phone_mask", message_type=kind)  # never the value: it may be a full number
    return None


def _row(row: object, kind: str) -> object:
    if isinstance(row, dict) and "phoneMask" in row:
        return {**row, "phoneMask": _mask(row["phoneMask"], kind)}
    return row


def guard_masks(message: dict[str, Any]) -> dict[str, Any]:
    """`message` with every phone mask checked (plan D15): a mask or null, never anything else."""
    kind = str(message.get("type"))
    out = dict(message)
    if "bid" in out:
        out["bid"] = _row(out["bid"], kind)
    if isinstance(out.get("recentBids"), list):
        out["recentBids"] = [_row(r, kind) for r in out["recentBids"]]
    if "leaderPhoneMask" in out:
        out["leaderPhoneMask"] = _mask(out["leaderPhoneMask"], kind)
    return out


# The fields each server message may carry: exactly the properties ws-events.schema.json gives it
# (`tests/unit/live/test_messages.py::test_allowed_fields_are_the_schemas` keeps the two equal).
_BASE: Final = frozenset({"type", "dropId", "seq", "serverTime"})
BID_ROW_FIELDS: Final = frozenset({"seq", "handle", "phoneMask", "at"})
PHASE_FIELDS: Final = frozenset({"fromS", "resetS", "kind"})  # `kind`: B26b (0.13.28)
LOBBY_PHASE_FIELDS: Final = frozenset({"index", "kind", "resetS"})
_LOBBY: Final = _BASE | {
    "status",
    "deadlineAt",
    "pausedAt",
    "phase",
    "nextPhaseAt",
    "registeredCount",
    "bidCount",
    "joinOpen",
}
ALLOWED_FIELDS: Final[dict[str, frozenset[str]]] = {
    "snapshot": _BASE
    | {
        "status",
        "startAt",
        "startedAt",
        "pausedTotalMs",
        "pausedAt",
        "deadlineAt",
        "phaseIndex",
        "resetS",
        "nextPhaseAt",
        "phases",
        "ladderSantim",
        "entryFeeSantim",
        "maxSpendSantim",
        "maxBids",
        "bidCount",
        "registeredCount",
        "leaderHandle",
        "leaderPhoneMask",
        "recentBids",
        "isRegistered",
    },
    "registered": _BASE | {"registeredCount"},
    "started": _BASE | {"startedAt", "deadlineAt", "resetS"},
    "bid": _BASE
    | {"bid", "fromSeq", "recentBids", "deadlineAt", "leaderHandle", "bidCount", "phaseIndex", "resetS"},
    "phase.soon": _BASE | {"nextPhaseIndex", "at", "newResetS"},
    "paused": _BASE | {"reason", "pausedAt", "remainingMs"},
    "resumed": _BASE | {"deadlineAt", "pausedTotalMs"},
    "closed": _BASE | {"closedAt", "winnerHandle", "totalBids", "finalHash"},
    "cancelled": _BASE | {"reason"},
    "postponed": _BASE | {"startAt", "postponedFromStartAt"},  # B25: the new start, the first one
    "you": _BASE
    | {
        "isRegistered",
        "entryPaidSantim",
        "bidsUsed",
        "spentSantim",
        "nextBidNumber",
        "nextFeeSantim",
        "balanceSantim",
        "freeTokens",
        "maxBids",
        "isLeader",
        "todaySpentSantim",
        "dailyLimitSantim",
        "monthSpentSantim",
        "monthlyLimitSantim",
        "breakUntil",
    },
    LOBBY: _LOBBY,
    LOBBY_TICK: _LOBBY,
    "pong": frozenset({"type", "t0", "serverTime"}),
    "error": frozenset({"type", "code", "dropId", "serverTime"}),
}


def _only(value: object, fields: frozenset[str]) -> object:
    return {k: v for k, v in value.items() if k in fields} if isinstance(value, dict) else value


def trim(message: dict[str, Any]) -> dict[str, Any] | None:
    """`message` with only the fields its type may carry, nested bid rows and phases too: a producer that
    adds a field by mistake (say, a user id) can't send it to every socket of a drop (B08 security review).
    None for a type the schema doesn't know (logged by type; the caller drops it)."""
    kind = str(message.get("type"))
    fields = ALLOWED_FIELDS.get(kind)
    if fields is None:
        log.error("live_unknown_outgoing_type", message_type=kind[:40])
        return None
    out = {k: v for k, v in message.items() if k in fields}
    if "bid" in out:
        out["bid"] = _only(out["bid"], BID_ROW_FIELDS)
    if isinstance(out.get("recentBids"), list):
        out["recentBids"] = [_only(r, BID_ROW_FIELDS) for r in out["recentBids"]]
    if isinstance(out.get("phases"), list):
        out["phases"] = [_only(p, PHASE_FIELDS) for p in out["phases"]]
    if "phase" in out:
        out["phase"] = _only(out["phase"], LOBBY_PHASE_FIELDS)
    return out
