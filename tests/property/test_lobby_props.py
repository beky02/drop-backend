"""The lobby ends exact (B21a, plan §2 row 11): for any interleaving of commits, relay deliveries, outsiders'
subscriptions, held snapshot reads, pauses and resumes and the fake clock moving, every lobby socket ends
holding the lobby of the drop's final state once the stream is quiet, never gets a bid, `registered`, `you` or
a snapshot of a drop that hasn't ended, and gets no tick after `closed`."""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from app.modules.live.lobby import build_lobby
from tests.property._settings import PROPERTY
from tests.unit.live.fakes import DROP, bid, lifecycle, registered, settle
from tests.unit.live.test_hub_modes import DROP_CH, TICK_MS, Rig

STEPS = st.lists(
    st.sampled_from(
        ["commit", "commit", "deliver", "deliver", "sub", "hold", "release", "pause", "join", "tick", "close"]
    ),
    max_size=30,
)


def _last_lobby(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    lobbies = [m for m in messages if m["type"] in ("lobby", "lobby.tick")]
    if not lobbies:
        return None
    return {k: v for k, v in lobbies[-1].items() if k not in ("type", "serverTime")}


async def _scenario(steps: list[str]) -> None:
    rig = Rig()
    pending: deque[dict[str, Any]] = deque()
    subs: list[asyncio.Task[None]] = []
    closed = False
    for step in steps:
        if closed and step in ("commit", "pause", "join", "close"):
            continue
        if step == "commit":
            rig.source.seq[DROP] += 1
            pending.append(bid(rig.source.seq[DROP]))
        elif step == "deliver" and pending:
            rig.feed.publish(DROP_CH, pending.popleft())
        elif step == "sub":
            c = await rig.client()
            subs.append(asyncio.create_task(rig.hub.sub(c.conn, DROP)))
        elif step == "hold":
            rig.source.hold()
        elif step == "release":
            rig.source.release()
        elif step == "pause":  # pause, or resume a paused drop (the relay delivers in commit order)
            paused = rig.source.status[DROP] == "PAUSED"
            rig.source.status[DROP] = "LIVE" if paused else "PAUSED"
            pending.append(lifecycle("resumed" if paused else "paused", rig.source.seq[DROP]))
        elif step == "join":
            rig.source.count += 1
            pending.append(registered(rig.source.count))
        elif step == "tick":
            await rig.time.advance(TICK_MS // 2)
        elif step == "close":
            rig.source.status[DROP] = "AWARDED"
            pending.append(lifecycle("closed", rig.source.seq[DROP]))
            closed = True
        await asyncio.sleep(0)
    rig.source.release()
    while pending:
        rig.feed.publish(DROP_CH, pending.popleft())
        await asyncio.sleep(0)
    await asyncio.gather(*subs)
    await settle()
    for _ in range(3):  # the last marks: a build per interval
        await rig.time.advance(TICK_MS)
    snap = await rig.source.snapshot(DROP)
    assert snap is not None
    final = build_lobby(snap, rig.time.db_ms())
    for c in rig.clients:
        sent = c.transport.sent
        kinds = [m["type"] for m in sent]
        assert not {"bid", "registered", "you"} & set(kinds), kinds
        # a snapshot only of an ended drop (anyone may read it); never of a SCHEDULED, LIVE or PAUSED one
        assert all(m["status"] == "AWARDED" for m in sent if m["type"] == "snapshot"), sent
        if "closed" in kinds:
            assert "lobby.tick" not in kinds[kinds.index("closed") :], kinds
            continue
        if final is not None and "lobby" in kinds:
            assert _last_lobby(sent) == final.fields, (kinds, _last_lobby(sent), final.fields)
    for c in rig.clients:
        c.leave()
    await rig.hub.aclose()
    assert rig.validator.invalid == 0


@PROPERTY
@given(steps=STEPS)
def test_lobby_ends_exact(steps: list[str]) -> None:
    asyncio.run(asyncio.wait_for(_scenario(steps), timeout=10))  # a hung sub fails here instead of hanging
