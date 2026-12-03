"""`live.messages` (B08 plan §3.2, D11, D15): client messages as the schema allows them, every server message
builder against the schema, and the phone-mask guard."""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

from app.modules.live.messages import (
    ALLOWED_FIELDS,
    BID_ROW_FIELDS,
    ERROR_NOT_FOUND,
    ERROR_TOO_MANY_SUBSCRIPTIONS,
    LIFECYCLE_TYPES,
    LOBBY_PHASE_FIELDS,
    PHASE_FIELDS,
    Ping,
    Sub,
    Unsub,
    error,
    guard_masks,
    parse_client,
    pong,
    stamped,
    trim,
)
from tests.unit.live.fakes import DROP, bid, lifecycle, registered, you

NOW = "2026-11-22T17:01:00.000Z"
MASK = "+251 9•• ••• •42"


def _validator(ws_schema: dict[str, Any], definition: str) -> Draft202012Validator:
    return Draft202012Validator(
        {"$ref": f"#/$defs/{definition}", "$defs": ws_schema["$defs"]}, format_checker=FormatChecker()
    )


CLIENT_SAMPLES: list[Any] = [
    {"type": "sub", "dropId": str(DROP)},
    {"type": "unsub", "dropId": str(DROP)},
    {"type": "sub", "dropId": str(DROP).upper()},
    {"type": "sub", "dropId": "not-a-uuid"},
    {"type": "sub"},
    {"type": "sub", "dropId": str(DROP), "extra": 1},
    {"type": "sub", "dropId": 42},
    {"type": "unsub", "dropId": None},
    {"type": "bid", "dropId": str(DROP)},
    {"type": "you"},
    ["sub", str(DROP)],
    "sub",
    None,
]


@pytest.mark.parametrize("sample", CLIENT_SAMPLES, ids=lambda s: json.dumps(s)[:40])
def test_client_messages(ws_schema: dict[str, Any], sample: Any) -> None:
    """`sub` and `unsub` are acted on exactly when the schema allows them; anything else is ignored."""
    parsed = parse_client(json.dumps(sample))
    assert (parsed is not None) == _validator(ws_schema, "ClientMessage").is_valid(sample)
    if parsed is not None:
        assert isinstance(parsed, Sub | Unsub) and parsed.drop_id == DROP


@pytest.mark.parametrize(
    ("raw", "t0"),
    [
        ('{"type":"ping","t0":1764608400123}', 1764608400123),
        ('{"type":"ping","t0":12.5}', 12.5),
        ('{"type":"ping"}', 0),
        ('{"type":"ping","t0":"evil"}', 0),
        ('{"type":"ping","t0":true}', 0),
        ('{"type":"ping","t0":NaN}', 0),
        ('{"type":"ping","t0":' + "9" * 400 + "}", 0),  # too big for a float: isfinite would raise
    ],
    ids=["ms", "fraction", "missing", "string", "bool", "nan", "huge"],
)
def test_every_ping_is_answered(raw: str, t0: float) -> None:
    """A ping is always answered (B01), echoing `t0` only if it is a finite number."""
    assert parse_client(raw) == Ping(t0)


@pytest.mark.parametrize("raw", ["", "not json", "[1, 2", "{}", '{"type": 1}'])
def test_junk_is_ignored(raw: str) -> None:
    assert parse_client(raw) is None


def _outbox_payloads() -> list[dict[str, Any]]:
    out = [bid(1), bid(2, mask=MASK), registered(4), you(3), you(3, registered=False)]
    out += [lifecycle(kind, 2) for kind in sorted(LIFECYCLE_TYPES)]
    coalesced = {**bid(5), "fromSeq": 3, "recentBids": [bid(s)["bid"] for s in (3, 4, 5)]}
    return [*out, coalesced]


@pytest.mark.parametrize("payload", _outbox_payloads(), ids=lambda p: f"{p['type']}-{p['seq']}")
def test_every_builder_validates(ws_schema: dict[str, Any], payload: dict[str, Any]) -> None:
    """What the gateway sends for each relayed payload: the payload plus `serverTime` (B05–B07 hand-offs)."""
    message = guard_masks(stamped(payload, NOW))
    _validator(ws_schema, "ServerMessage").validate(message)
    assert {k: v for k, v in message.items() if k != "serverTime"} == payload


@pytest.mark.parametrize("code", [ERROR_NOT_FOUND, ERROR_TOO_MANY_SUBSCRIPTIONS])
def test_error_and_pong_validate(ws_schema: dict[str, Any], code: str) -> None:
    server = _validator(ws_schema, "ServerMessage")
    server.validate(error(code, uuid.uuid4(), NOW))
    server.validate(pong(1764608400123, NOW))
    assert not server.is_valid(error("OTHER", uuid.uuid4(), NOW))


@pytest.mark.parametrize(
    "bad", ["+251912345642", "0912345642", "+251 9•• ••• •4", "+251 9•• ••• •42 ", 912345642, "", "null"]
)
def test_phone_mask_guard(caplog: pytest.LogCaptureFixture, bad: object) -> None:
    """Anything but a mask or null goes out as null (rule 11), and the log line has no value."""
    message = {
        **bid(1, mask=MASK),
        "recentBids": [{**bid(1)["bid"], "phoneMask": bad}, bid(2, mask=MASK)["bid"]],
        "leaderPhoneMask": bad,
    }
    message["bid"] = {**message["bid"], "phoneMask": bad}
    caplog.set_level(logging.DEBUG)
    out = guard_masks(message)
    assert out["bid"]["phoneMask"] is None and out["leaderPhoneMask"] is None
    assert [r["phoneMask"] for r in out["recentBids"]] == [None, MASK]
    assert "912345642" not in caplog.text and "0912" not in caplog.text


def test_phone_mask_guard_keeps_masks_and_nulls() -> None:
    message = {**bid(1, mask=MASK), "leaderPhoneMask": None}
    assert guard_masks(message) == message
    assert guard_masks({"type": "pong", "t0": 1, "serverTime": NOW}) == {
        "type": "pong",
        "t0": 1,
        "serverTime": NOW,
    }


# ------------------------------------------------------------------ trim (B08 security review)
def test_allowed_fields_are_the_schemas(ws_schema: dict[str, Any]) -> None:
    """The allow-list is the schema's properties, type by type (a drift either way fails here)."""
    defs = ws_schema["$defs"]
    base = set(defs["base"]["properties"]) | {"type"}
    from_schema: dict[str, set[str]] = {}
    for ref in defs["ServerMessage"]["oneOf"]:
        definition = defs[ref["$ref"].rsplit("/", 1)[-1]]
        props = set(definition["properties"])
        if definition.get("allOf"):
            props |= base
        from_schema[definition["properties"]["type"]["const"]] = props
    assert {k: set(v) for k, v in ALLOWED_FIELDS.items()} == from_schema
    assert set(BID_ROW_FIELDS) == set(defs["bidRow"]["properties"])
    assert set(PHASE_FIELDS) == set(defs["phase"]["properties"])
    assert set(LOBBY_PHASE_FIELDS) == set(defs["lobbyFields"]["properties"]["phase"]["properties"])


def test_trim_keeps_only_schema_fields(ws_schema: dict[str, Any]) -> None:
    leaky = {
        **stamped(bid(3, mask=MASK), NOW),
        "userId": "0190f0a0-0000-7000-8000-0000000000a1",  # a producer bug
        "recentBids": [{**bid(2)["bid"], "msisdn": "+251912345642"}, bid(3)["bid"]],
        "fromSeq": 2,
    }
    leaky["bid"] = {**leaky["bid"], "userId": "x"}
    out = trim(leaky)
    assert out is not None and "userId" not in out and "userId" not in out["bid"]
    assert all(set(r) <= BID_ROW_FIELDS for r in out["recentBids"])
    _validator(ws_schema, "ServerMessage").validate(out)
    snap = {
        "type": "snapshot",
        "phases": [{"fromS": 0, "resetS": 300, "kind": "WARMUP", "secret": 1}],
        "extra": 2,
    }
    assert trim(snap) == {"type": "snapshot", "phases": [{"fromS": 0, "resetS": 300, "kind": "WARMUP"}]}
    lobby = {
        "type": "lobby.tick",
        "phase": {"index": 1, "resetS": 180, "kind": "HEATING", "fromS": 1200},
        "leaderHandle": "x",
    }
    assert trim(lobby) == {
        "type": "lobby.tick",
        "phase": {"index": 1, "resetS": 180, "kind": "HEATING"},
    }  # B26b


def test_trim_keeps_the_postpones_start(ws_schema: dict[str, Any]) -> None:
    """B25 (0.13.32): `postponed` carries the new start and the first one through the gateway (both required
    since 0.13.34: B25a removed the funding gate's `postponed`, which had neither)."""
    moved = {
        **stamped(
            {
                "type": "postponed",
                "dropId": str(DROP),
                "seq": 0,
                "startAt": "2026-12-02T17:00:00.000Z",
                "postponedFromStartAt": "2026-12-01T17:00:00.000Z",
            },
            NOW,
        ),
        "reason": "an admin's note",  # never sent: a postpone's reasons aren't shown to users
    }
    out = trim(moved)
    assert out is not None and "reason" not in out
    assert (out["startAt"], out["postponedFromStartAt"]) == (moved["startAt"], moved["postponedFromStartAt"])
    _validator(ws_schema, "ServerMessage").validate(out)
    # B25a plan D9: an old funding gate's `postponed` (no times) still in the outbox at the deploy is
    # forwarded as stored, and the 0.13.34 schema refuses it (both times required): a staging-only window
    gate = trim(stamped({"type": "postponed", "dropId": str(DROP), "seq": 0}, NOW))
    assert gate is not None
    with pytest.raises(ValidationError):
        _validator(ws_schema, "ServerMessage").validate(gate)


def test_trim_refuses_unknown_types() -> None:
    assert trim({"type": "drop.published", "dropId": str(DROP)}) is None
    assert trim({"no": "type"}) is None
