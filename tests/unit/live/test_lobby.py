"""The lobby builder (B21a, ADR-019 §3): a LIVE or PAUSED drop's card clock and counts from its public
snapshot, at the gateway's estimate of the DB clock (never before the read), valid against the WS schema, with
nothing per user and no bid, handle or mask."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from app.core.clock import Phase, to_ms
from app.modules.live.lobby import build_lobby
from app.modules.live.messages import LOBBY, LOBBY_TICK, trim
from app.modules.live.snapshot import PublicSnapshot
from tests.unit.live.fakes import DROP, START, FakeSource

NOW = START + timedelta(minutes=1)


async def _snap(status: str = "LIVE", seq: int = 3, **deadline: timedelta) -> PublicSnapshot:
    source = FakeSource(now_ms=lambda: to_ms(NOW))
    source.status[DROP], source.seq[DROP] = status, seq
    if deadline:
        source.deadline[DROP] = START + deadline["deadline_in"]
    snap = await source.snapshot(DROP)
    assert snap is not None
    return snap


def _valid(ws_schema: dict[str, Any], message: dict[str, Any]) -> None:
    Draft202012Validator(
        {"$ref": "#/$defs/ServerMessage", "$defs": ws_schema["$defs"]}, format_checker=FormatChecker()
    ).validate(message)


async def test_live_lobby(ws_schema: dict[str, Any]) -> None:
    lobby = build_lobby(await _snap(), to_ms(NOW))
    assert lobby is not None
    assert lobby.fields == {
        "dropId": str(DROP),
        "seq": 3,
        "status": "LIVE",
        "deadlineAt": "2026-11-22T17:05:00.000Z",
        "pausedAt": None,
        "phase": {"index": 0, "kind": "WARMUP", "resetS": 300},
        "nextPhaseAt": "2026-11-22T17:20:00.000Z",
        "registeredCount": 7,
        "bidCount": 3,
        "joinOpen": True,
    }
    assert lobby.changes_at == to_ms(START + timedelta(minutes=5))  # 0:00 comes before the next phase
    for kind in (LOBBY, LOBBY_TICK):
        message = {**lobby.message(kind), "serverTime": "2026-11-22T17:01:00.000Z"}
        assert trim(message) == message  # every field is the schema's
        _valid(ws_schema, message)


async def test_the_phase_is_at_build_time_not_read_time() -> None:
    snap = await _snap(deadline_in=timedelta(minutes=30))
    lobby = build_lobby(snap, to_ms(START + timedelta(minutes=21)))  # the read was at 17:01
    assert lobby is not None and lobby.fields["phase"] == {"index": 1, "kind": "HEATING", "resetS": 180}


async def test_last_call_in_the_lobby(ws_schema: dict[str, Any]) -> None:
    """B26b: past 60 minutes of live time the lobby names Last call (LAST, 0:10), as the snapshot's phases."""
    snap = await _snap(deadline_in=timedelta(minutes=70))
    lobby = build_lobby(snap, to_ms(START + timedelta(minutes=61)))
    assert lobby is not None and lobby.fields["phase"] == {"index": 4, "kind": "LAST", "resetS": 10}
    assert lobby.fields["phase"]["kind"] == snap.payload["phases"][4]["kind"]
    _valid(ws_schema, {**lobby.message(), "serverTime": "2026-11-22T18:01:00.000Z"})


async def test_lobby_kind_null_past_five_phases(ws_schema: dict[str, Any]) -> None:
    """Plan D2: a drop of 6-8 phases has no kinds: the lobby's `phase.kind` is null, sent and valid."""
    snap = await _snap(deadline_in=timedelta(minutes=30))
    six = tuple(Phase(60 * i, 300 - 30 * i) for i in range(6))
    snap = replace(snap, view=replace(snap.view, phases=six, phase_kinds=None))
    lobby = build_lobby(snap, to_ms(START + timedelta(minutes=3, seconds=30)))
    assert lobby is not None and lobby.fields["phase"] == {"index": 3, "kind": None, "resetS": 210}
    _valid(ws_schema, {**lobby.message(), "serverTime": "2026-11-22T17:03:30.000Z"})


async def test_never_before_the_read() -> None:
    """An estimate behind the DB clock can't show the read's state at an earlier time."""
    snap = await _snap(deadline_in=timedelta(minutes=30))
    early = build_lobby(snap, to_ms(NOW) - 60_000)
    assert early is not None and early == build_lobby(snap, to_ms(NOW))


async def test_paused_lobby_is_frozen_and_closed_to_joins(ws_schema: dict[str, Any]) -> None:
    lobby = build_lobby(await _snap("PAUSED"), to_ms(NOW) + 3_600_000)
    assert lobby is not None
    assert (lobby.fields["status"], lobby.fields["pausedAt"], lobby.fields["joinOpen"]) == (
        "PAUSED",
        "2026-11-22T17:02:00.000Z",
        False,
    )
    assert lobby.changes_at is None
    _valid(ws_schema, {**lobby.message(), "serverTime": "2026-11-22T18:01:00.000Z"})


async def test_past_0_00_the_join_is_closed() -> None:
    lobby = build_lobby(await _snap(), to_ms(START + timedelta(minutes=5)))
    assert lobby is not None and lobby.fields["joinOpen"] is False and lobby.changes_at is None


@pytest.mark.parametrize("status", ["SCHEDULED", "POSTPONED", "AWARDED", "NO_WINNER", "CANCELLED"])
async def test_no_lobby_unless_live_or_paused(status: str) -> None:
    assert build_lobby(await _snap(status), to_ms(NOW)) is None


async def test_nothing_per_user_or_per_bid() -> None:
    snap = await _snap(seq=5)
    lobby = build_lobby(snap, to_ms(NOW))
    assert lobby is not None
    text = json.dumps(lobby.message())
    assert "Bidder_" not in text and "phoneMask" not in text and "leader" not in text
    assert str(snap.leader_user_id) not in text
