"""B21b (request 005, criterion 6): a client that pings at the interval `GET /config` serves
(`live.minPingIntervalMs`) is never closed 1008, on the budget's injected clock (`MessageBudget.take(now)`),
and a configuration where it could be refuses to start (`Settings.client_ping_budget`)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.modules.live.connection import MessageBudget
from tests.unit.live.fakes import settings

MINUTE_S = 60.0


def _pings_for_a_minute(
    budget: MessageBudget, *, interval_s: float, subs: int, offset_s: float, late_s: float = 0.0
) -> list[bool]:
    """A `sub` in every slot at connect, then a ping every `interval_s` from `offset_s` for a minute, every
    other one arriving `late_s` late (network jitter: the next one is on time)."""
    taken = [budget.take(0.0) for _ in range(subs)]
    k = 0
    while (t := offset_s + k * interval_s) <= MINUTE_S:
        taken.append(budget.take(t + (late_s if k % 2 else 0.0)))
        k += 1
    return taken


@pytest.mark.parametrize("late_ms", [0, 300, 1900])
@pytest.mark.parametrize("offset_ms", range(0, 2000, 250))
def test_pinging_at_the_served_interval_never_reaches_1008(offset_ms: int, late_ms: int) -> None:
    s = settings()
    assert s.live_min_ping_interval_ms == 2000  # the contract's "every 2 s or more"
    budget = MessageBudget(s.gateway_client_msg_limit, s.gateway_client_msg_window_s)
    taken = _pings_for_a_minute(
        budget,
        interval_s=s.live_min_ping_interval_ms / 1000,
        subs=s.gateway_max_subscriptions,
        offset_s=offset_ms / 1000,
        late_s=late_ms / 1000,
    )
    assert len(taken) >= s.gateway_max_subscriptions + 30 and all(taken)


@pytest.mark.parametrize("late_ms", [0, 300, 1900])
def test_at_the_guards_edge_a_jittered_client_still_fits(late_ms: int) -> None:
    """The guard's own limit (a ping late, the next on time: `ceil(window / interval) + 1` pings and a sub in
    every slot) keeps a client that follows the contract open."""
    s = settings()
    edge = settings(gateway_client_msg_limit=s.client_ping_budget())
    budget = MessageBudget(edge.gateway_client_msg_limit, edge.gateway_client_msg_window_s)
    taken = _pings_for_a_minute(
        budget, interval_s=2.0, subs=edge.gateway_max_subscriptions, offset_s=0.0, late_s=late_ms / 1000
    )
    assert all(taken)


def test_the_budget_still_closes_a_flood() -> None:
    """The check above can fail: a client sending faster than the budget is refused within one window."""
    s = settings()
    budget = MessageBudget(s.gateway_client_msg_limit, s.gateway_client_msg_window_s)
    taken = [budget.take(i * 0.1) for i in range(s.gateway_client_msg_limit + 1)]  # one window, 0.1 s apart
    assert all(taken[:-1]) and not taken[-1]


def test_the_default_budget_leaves_room() -> None:
    s = settings()
    assert s.client_ping_budget() == 5 + 1 + 10 <= s.gateway_client_msg_limit == 30


@pytest.mark.parametrize(
    ("overrides", "ok"),
    [
        ({"gateway_client_msg_limit": 16}, True),  # 5 pings + 1 late + 10 subs: exactly the limit
        ({"gateway_client_msg_limit": 15}, False),
        ({"live_min_ping_interval_ms": 500}, False),  # 20 + 1 + 10 = 31
        ({"live_min_ping_interval_ms": 500, "gateway_client_msg_limit": 31}, True),
        ({"live_min_ping_interval_ms": 500, "gateway_max_subscriptions": 9}, True),  # 21 + 9
        ({"gateway_client_msg_window_s": 36.0}, True),  # 18 + 1 + 10 = 29
        ({"gateway_client_msg_window_s": 39.0}, False),  # ceil(19.5) = 20, + 1 + 10 = 31
        ({"live_min_ping_interval_ms": 3000}, True),  # ceil(10 / 3) = 4, + 1 + 10
    ],
)
def test_a_budget_that_could_close_a_pinging_client_refuses_to_start(
    overrides: dict[str, int], ok: bool
) -> None:
    if ok:
        assert settings(**overrides).client_ping_budget() <= settings(**overrides).gateway_client_msg_limit
    else:
        with pytest.raises(ValidationError, match="GATEWAY_CLIENT_MSG_LIMIT"):
            settings(**overrides)
