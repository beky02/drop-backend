"""The lobby (WS `lobby` / `lobby.tick`; B21a, ADR-019 §3): what someone who isn't in a LIVE or PAUSED drop
sees of it. Pure: built from the drop's public snapshot at a time on the database clock (the gateway's
estimate of it, never earlier than the read itself), so the phase is right even for a snapshot read a moment
earlier.

It is the drop card's clock and counts (`status`, `deadlineAt`, `pausedAt`, `phase {index, kind, resetS}`,
`nextPhaseAt`, `registeredCount`, `bidCount`, `joinOpen`): no bid, no handle, no mask, nothing per user.
`phase.kind` (B26b) is the kind of the phase at `index`, from the kinds the snapshot read (null for a drop of
6–8 phases). `seq` is the drop's last bid seq, as everywhere.
`changes_at` is when the fields next change with nothing else happening (`core.live.lobby_clock`): the hub
ticks then.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.core.clock import from_ms, to_ms
from app.core.hashchain import iso_ms
from app.core.live import lobby_clock
from app.core.schedule import kind_at
from app.modules.live.messages import LOBBY
from app.modules.live.snapshot import PublicSnapshot


@dataclass(frozen=True, slots=True)
class LobbyView:
    fields: dict[str, Any]  # the message without `type` and `serverTime`: what "changed" compares
    changes_at: int | None  # DB ms

    def message(self, kind: str = LOBBY) -> dict[str, Any]:
        return {"type": kind, **self.fields}


def _iso(ms: int | None) -> str | None:
    return None if ms is None else iso_ms(from_ms(ms))


def _ms(value: Any) -> int | None:
    return None if value is None else to_ms(value)


def build_lobby(snap: PublicSnapshot, now_ms: int) -> LobbyView | None:
    """The lobby of the drop `snap` read, at `now_ms` (DB ms), or None unless it is LIVE or PAUSED."""
    view = snap.view
    clock = lobby_clock(
        view.status,
        started_at=_ms(view.started_at),
        deadline_at=_ms(view.deadline_at),
        paused_at=_ms(view.paused_at),
        paused_total_ms=view.paused_total_ms,
        now=max(now_ms, snap.read_at_ms),
        phases=view.phases,
    )
    if clock is None:
        return None
    fields = {
        "dropId": str(view.id),
        "seq": view.last_seq,
        "status": view.status,
        "deadlineAt": _iso(clock.deadline_at),
        "pausedAt": _iso(clock.paused_at),
        "phase": {
            "index": clock.phase_index,
            "kind": kind_at(view.phase_kinds, clock.phase_index),
            "resetS": clock.reset_s,
        },
        "nextPhaseAt": _iso(clock.next_phase_at),
        "registeredCount": snap.registered,
        "bidCount": view.last_seq,
        "joinOpen": clock.join_open,
    }
    return LobbyView(fields, clock.changes_at)
