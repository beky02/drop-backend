"""`live.snapshot.build_snapshot` (B08 plan §3.3, D9, D10): every status's snapshot validates against the
schema once the hub adds `serverTime` and `isRegistered`; masks and the leader per D10."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from app.core.clock import DEFAULT_PHASES, Phase
from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.money import Santim
from app.core.schedule import PHASE_KINDS
from app.modules.bids.interface import RecentBid
from app.modules.drops.interface import LiveDrop
from app.modules.live.snapshot import build_snapshot
from app.modules.users.interface import BidIdentity

START = datetime(2026, 11, 22, 17, 0, tzinfo=UTC)
A, B = uuid.UUID(int=0xA), uuid.UUID(int=0xB)
MASK_B = "+251 9•• ••• •42"


def view(status: str, **kw: Any) -> LiveDrop:
    base: dict[str, Any] = {
        "id": uuid.UUID("0190f0a0-0000-7000-8000-000000000001"),
        "status": status,
        "start_at": START,
        "ladder": DEFAULT_LADDER_SANTIM,
        "phases": DEFAULT_PHASES,
        "phase_kinds": PHASE_KINDS,
        "max_duration_s": 10_800,
        "entry_fee_santim": Santim(1000),
        "started_at": START,
        "deadline_at": START + timedelta(minutes=5),
        "paused_at": None,
        "paused_total_ms": 0,
        "last_seq": 2,
        "leader_user_id": B,
        "closed_at": None,
        "now": START + timedelta(minutes=1),
    }
    base.update(kw)
    return LiveDrop(**base)


BIDS = [
    RecentBid(1, A, "Abel_77", START + timedelta(seconds=10)),
    RecentBid(2, B, "Meron_19", START + timedelta(seconds=20)),
]
IDS = {A: BidIdentity("Abel_77", None), B: BidIdentity("Meron_19", MASK_B)}


def sent(payload: dict[str, Any], registered: bool = False) -> dict[str, Any]:
    return {**payload, "serverTime": "2026-11-22T17:01:00.000Z", "isRegistered": registered}


def validate(ws_schema: dict[str, Any], message: dict[str, Any]) -> None:
    Draft202012Validator(ws_schema, format_checker=FormatChecker()).validate(message)


STATUSES: dict[str, dict[str, Any]] = {
    "SCHEDULED": {"started_at": None, "deadline_at": None, "last_seq": 0, "leader_user_id": None},
    "LIVE": {},
    "PAUSED": {"paused_at": START + timedelta(minutes=2)},
    "AWARDED": {"closed_at": START + timedelta(minutes=5)},
    "NO_WINNER": {"closed_at": START + timedelta(minutes=5), "last_seq": 0, "leader_user_id": None},
    "CANCELLED": {},
    "POSTPONED": {"started_at": None, "deadline_at": None, "last_seq": 0, "leader_user_id": None},
    "FULFILLED": {"closed_at": START + timedelta(minutes=5)},
    "FORFEITED": {"closed_at": START + timedelta(minutes=5)},
}


@pytest.mark.parametrize("status", sorted(STATUSES))
def test_every_status_validates(ws_schema: dict[str, Any], status: str) -> None:
    v = view(status, **STATUSES[status])
    bids = BIDS if v.last_seq else []
    payload = build_snapshot(v, registered=7, bids=bids, identities=IDS)
    for registered in (False, True):
        validate(ws_schema, sent(payload, registered))
    assert payload["status"] == ("AWARDED" if status in ("FULFILLED", "FORFEITED") else status)
    assert payload["seq"] == payload["bidCount"] == v.last_seq
    assert payload["registeredCount"] == 7 and payload["maxSpendSantim"] == 1000 + sum(DEFAULT_LADDER_SANTIM)


def test_live_clock_fields() -> None:
    p = build_snapshot(view("LIVE"), registered=2, bids=BIDS, identities=IDS)
    assert (p["deadlineAt"], p["phaseIndex"], p["resetS"]) == ("2026-11-22T17:05:00.000Z", 0, 300)
    assert p["nextPhaseAt"] == "2026-11-22T17:20:00.000Z" and p["pausedAt"] is None
    assert p["startedAt"] == "2026-11-22T17:00:00.000Z" and p["pausedTotalMs"] == 0
    assert p["phases"][1] == {"fromS": 1200, "resetS": 180, "kind": "HEATING"}


def test_phases_carry_their_kinds(ws_schema: dict[str, Any]) -> None:
    """B26b: every phase with the kind `drops.live_view` read (here the five defaults', Last call last)."""
    p = build_snapshot(view("LIVE"), registered=2, bids=BIDS, identities=IDS)
    assert p["phases"] == [
        {"fromS": 0, "resetS": 300, "kind": "WARMUP"},
        {"fromS": 1200, "resetS": 180, "kind": "HEATING"},
        {"fromS": 2100, "resetS": 60, "kind": "HOT"},
        {"fromS": 2700, "resetS": 30, "kind": "FINAL"},
        {"fromS": 3600, "resetS": 10, "kind": "LAST"},
    ]
    validate(ws_schema, sent(p))


def test_kinds_null_past_five_phases(ws_schema: dict[str, Any]) -> None:
    """Plan D2: a drop of 6-8 phases (admin create accepts them until B26c) has no kinds: every phase's is
    null, still sent, and valid."""
    six = tuple(Phase(60 * i, 300 - 30 * i) for i in range(6))
    p = build_snapshot(view("LIVE", phases=six, phase_kinds=None), registered=2, bids=BIDS, identities=IDS)
    assert [ph["kind"] for ph in p["phases"]] == [None] * 6
    validate(ws_schema, sent(p))


def test_paused_is_frozen_with_paused_at() -> None:
    v = view("PAUSED", paused_at=START + timedelta(minutes=2), now=START + timedelta(hours=2))
    p = build_snapshot(v, registered=2, bids=BIDS, identities=IDS)
    assert p["pausedAt"] == "2026-11-22T17:02:00.000Z"
    assert (p["deadlineAt"], p["nextPhaseAt"], p["phaseIndex"]) == (
        "2026-11-22T17:05:00.000Z",
        "2026-11-22T17:20:00.000Z",
        0,
    )


@pytest.mark.parametrize("status", ["SCHEDULED", "POSTPONED", "CANCELLED"])
def test_no_clock_statuses(status: str) -> None:
    p = build_snapshot(view(status, **STATUSES[status]), registered=0, bids=[], identities={})
    assert [p[k] for k in ("deadlineAt", "phaseIndex", "resetS", "nextPhaseAt", "pausedAt")] == [None] * 5


def test_masks_follow_each_bidders_current_choice_and_the_leader() -> None:
    """D10: an opted-out bidder shows null on every row; B (opted in) shows the mask; B leads."""
    p = build_snapshot(view("LIVE"), registered=2, bids=BIDS, identities=IDS)
    assert p["recentBids"] == [
        {"seq": 1, "handle": "Abel_77", "phoneMask": None, "at": "2026-11-22T17:00:10.000Z"},
        {"seq": 2, "handle": "Meron_19", "phoneMask": MASK_B, "at": "2026-11-22T17:00:20.000Z"},
    ]
    assert (p["leaderHandle"], p["leaderPhoneMask"]) == ("Meron_19", MASK_B)
    hidden = build_snapshot(view("LIVE", leader_user_id=A), registered=2, bids=BIDS, identities=IDS)
    assert (hidden["leaderHandle"], hidden["leaderPhoneMask"]) == ("Abel_77", None)


def test_cancelled_has_no_leader() -> None:
    p = build_snapshot(view("CANCELLED"), registered=0, bids=BIDS, identities=IDS)
    assert (p["leaderHandle"], p["leaderPhoneMask"]) == (None, None)
    assert len(p["recentBids"]) == 2  # the bids stay visible (history)


def test_a_missing_user_row_shows_the_hashed_handle_without_a_mask() -> None:
    p = build_snapshot(view("LIVE"), registered=2, bids=BIDS, identities={})
    assert (p["leaderHandle"], p["leaderPhoneMask"]) == ("Meron_19", None)
    assert [r["phoneMask"] for r in p["recentBids"]] == [None, None]
