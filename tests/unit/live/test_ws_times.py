"""B21b (request 005, criterion 5): every time field of every server message type has milliseconds.

`tests/_ws_times.py` is the check (the schema's `$defs` with the millisecond pattern on every `date-time`),
which `tests/_gateway.py` runs on every frame every gateway test receives; the gateway test that makes every
type (`test_every_server_message_type_is_produced_and_valid`) is its proof on the real producers. Here,
without a database: the check reaches every time field of every type, and refuses each one written without
milliseconds.
"""

from __future__ import annotations

import copy
import uuid
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from app.core.clock import to_ms
from app.modules.live.lobby import build_lobby
from app.modules.live.messages import LIFECYCLE_TYPES, LOBBY, LOBBY_TICK, error, guard_masks, pong, stamped
from tests._ws_times import MS_TIME_RE, time_fields, with_ms_times
from tests.unit.live.fakes import DROP, START, FakeSource, bid, lifecycle, registered, you

NOW = "2026-11-22T17:01:00.000Z"
NOW_MS = to_ms(START) + 60_000


async def _snapshots() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for status in ("LIVE", "PAUSED"):
        source = FakeSource(now_ms=lambda: NOW_MS)
        source.status[DROP], source.seq[DROP] = status, 3
        snap = await source.snapshot(DROP)
        assert snap is not None
        out.append({**snap.payload, "serverTime": NOW, "isRegistered": True})
        lobby = build_lobby(snap, NOW_MS)
        assert lobby is not None
        out += [{**lobby.message(kind), "serverTime": NOW} for kind in (LOBBY, LOBBY_TICK)]
    return out


async def _samples() -> list[dict[str, Any]]:
    """One message of every server type (more for the fields only some carry), as the gateway sends it."""
    relayed = [bid(1), registered(4), you(3), {**you(3), "breakUntil": "2026-11-23T17:00:00.000Z"}]
    relayed += [lifecycle(kind, 2) for kind in sorted(LIFECYCLE_TYPES)]
    relayed.append({**bid(5), "fromSeq": 3, "recentBids": [bid(s)["bid"] for s in (3, 4, 5)]})
    out = [guard_masks(stamped(p, NOW)) for p in relayed]
    return [*out, pong(1764608400123, NOW), error("NOT_FOUND", uuid.uuid4(), NOW), *await _snapshots()]


def _values(message: Any, path: str) -> list[str]:
    """The strings at `path` (`a.b`, `a[].b`) in `message`."""
    head, _, rest = path.partition(".")
    many = head.endswith("[]")
    value = message.get(head.removesuffix("[]")) if isinstance(message, dict) else None
    items = value if many and isinstance(value, list) else [value]
    if not rest:
        return [v for v in items if isinstance(v, str)]
    return [found for item in items for found in _values(item, rest)]


def _without_ms(message: dict[str, Any], path: str) -> dict[str, Any]:
    """`message` with every time at `path` written to the second (`…:00Z`, a valid RFC 3339 time)."""
    out = copy.deepcopy(message)
    head, _, rest = path.partition(".")
    key = head.removesuffix("[]")
    if head.endswith("[]"):
        out[key] = [_without_ms(item, rest) if rest else _cut(item) for item in out[key]]
    elif rest:
        out[key] = _without_ms(out[key], rest)
    else:
        out[key] = _cut(out[key])
    return out


def _cut(value: Any) -> Any:
    return value[:19] + "Z" if isinstance(value, str) else value


@pytest.fixture
def strict(ws_schema: dict[str, Any]) -> Draft202012Validator:
    return Draft202012Validator(
        {"$ref": "#/$defs/ServerMessage", "$defs": with_ms_times(ws_schema["$defs"])},
        format_checker=FormatChecker(),
    )


async def test_every_time_field_of_every_type_is_checked(
    ws_schema: dict[str, Any], strict: Draft202012Validator
) -> None:
    fields = time_fields(ws_schema["$defs"])
    assert all("serverTime" in paths for paths in fields.values())  # every type has one
    assert {"pausedAt"} <= fields["paused"] and {"bid.at", "recentBids[].at"} <= fields["bid"]
    assert {"startAt", "startedAt", "pausedAt", "deadlineAt", "nextPhaseAt", "recentBids[].at"} <= fields[
        "snapshot"
    ]
    samples = await _samples()
    assert {m["type"] for m in samples} == set(fields)
    reached: set[tuple[str, str]] = set()
    for message in samples:
        strict.validate(message)
        for path in sorted(fields[message["type"]]):
            values = _values(message, path)
            if not values:
                continue  # null here (another sample carries it)
            assert all(MS_TIME_RE.fullmatch(v) for v in values), (message["type"], path, values)
            assert not strict.is_valid(_without_ms(message, path)), (message["type"], path)
            reached.add((message["type"], path))
    assert reached == {(kind, path) for kind, paths in fields.items() for path in paths}
