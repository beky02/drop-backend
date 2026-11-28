"""The hub's no-gap rule as a property (B08 plan §3.3): for any interleaving of commits, relay deliveries,
subscriptions and (held) snapshot reads, every socket that applies the contract's client rules (dedupe a `bid`
whose seq it already has, a gap when `fromSeq` / `seq` is more than 1 ahead) never sees a gap and ends at the
last committed bid. The sockets are players: the room (B21a; the lobby has no gap rule)."""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from app.modules.live.hub import Hub, drop_channel
from tests.property._settings import PROPERTY
from tests.unit.live.fakes import DROP, Client, FakeFeed, FakeSource, bid, new_user, settings

STEPS = st.lists(
    st.sampled_from(["commit", "commit", "deliver", "sub", "hold", "release", "yield"]), max_size=40
)


def _replay(messages: list[dict[str, Any]]) -> int:
    """A client applying the contract's rules; returns the last bid seq it holds. Asserts no gap."""
    assert messages and messages[0]["type"] == "snapshot", [m["type"] for m in messages]
    last = -1
    for m in messages:
        if m["type"] == "snapshot":
            last = m["seq"]
        elif m["type"] == "bid":
            if m["seq"] <= last:
                continue  # dedupe
            assert m.get("fromSeq", m["seq"]) <= last + 1, (last, m.get("fromSeq"), m["seq"])
            last = m["seq"]
    return last


async def _scenario(steps: list[str]) -> None:
    feed, source = FakeFeed(), FakeSource()
    hub = Hub(feed, source, settings(gateway_bid_interval_ms=1))
    feed.start(hub)
    channel = drop_channel(DROP)
    pending: deque[dict[str, Any]] = deque()
    clients: list[Client] = []
    subs: list[asyncio.Task[None]] = []
    for step in steps:
        if step == "commit":
            source.seq[DROP] += 1
            pending.append(bid(source.seq[DROP]))
        elif step == "deliver" and pending:
            feed.publish(channel, pending.popleft())
        elif step == "sub":
            claims = new_user()
            source.registered_users.add(claims.user_id)
            client = Client(hub, claims, queue_max=10_000)
            assert await client.admit() is None
            clients.append(client)
            subs.append(asyncio.create_task(hub.sub(client.conn, DROP)))
        elif step == "hold":
            source.hold()
        elif step == "release":
            source.release()
        await asyncio.sleep(0)
    source.release()
    while pending:
        feed.publish(channel, pending.popleft())
        await asyncio.sleep(0)
    await asyncio.gather(*subs)
    await asyncio.sleep(0.01)  # the last coalescing window ends
    for _ in range(20):
        await asyncio.sleep(0)
    for client in clients:
        assert _replay(client.transport.sent) == source.seq[DROP]
        client.leave()
    await hub.aclose()


@PROPERTY
@given(steps=STEPS)
def test_snapshot_plus_stream_is_gap_free(steps: list[str]) -> None:
    asyncio.run(asyncio.wait_for(_scenario(steps), timeout=5))  # a hung sub fails here instead of hanging
