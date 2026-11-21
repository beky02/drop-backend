from __future__ import annotations

import hashlib
from typing import Any

import pytest

from app.core.audit_hash import audit_hash, canonical_json, require_json

AT = "2026-11-20T09:15:00.123Z"
BASE: dict[str, Any] = {
    "actor_type": "ADMIN",
    "actor_id": "0193a000-0000-7000-8000-000000000001",
    "action": "drop.cancel",
    "entity": "drop",
    "entity_id": "0193a000-0000-7000-8000-000000000002",
    "data": {"reason": "supplier", "refundSantim": 15800},
    "ip": "10.0.0.1",
    "at_iso": AT,
}


def test_known_vector() -> None:
    expected_payload = (
        '|{"action":"drop.cancel","actor_id":"0193a000-0000-7000-8000-000000000001","actor_type":"ADMIN",'
        '"at":"2026-11-20T09:15:00.123Z","data":{"reason":"supplier","refundSantim":15800},"entity":"drop",'
        '"entity_id":"0193a000-0000-7000-8000-000000000002","ip":"10.0.0.1"}'
    )
    assert audit_hash(None, **BASE) == hashlib.sha256(expected_payload.encode()).hexdigest()


def test_chains_to_prev() -> None:
    first = audit_hash(None, **BASE)
    second = audit_hash(first, **BASE)
    assert second != first
    assert second == hashlib.sha256((first + "|" + canonical_json({
        "action": "drop.cancel", "actor_id": BASE["actor_id"], "actor_type": "ADMIN", "at": AT,
        "data": BASE["data"], "entity": "drop", "entity_id": BASE["entity_id"], "ip": "10.0.0.1",
    })).encode()).hexdigest()  # fmt: skip


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("actor_type", "SYSTEM"),
        ("actor_id", None),
        ("action", "drop.pause"),
        ("entity", "user"),
        ("entity_id", None),
        ("data", {"reason": "supplier", "refundSantim": 15801}),
        ("ip", None),
        ("at_iso", "2026-11-20T09:15:00.124Z"),
    ],
)
def test_every_field_is_committed(field: str, value: object) -> None:
    assert audit_hash(None, **{**BASE, field: value}) != audit_hash(None, **BASE)


def test_key_order_and_unicode_do_not_matter_but_text_does() -> None:
    a = audit_hash(None, **{**BASE, "data": {"b": 1, "a": "ሰላም"}})
    b = audit_hash(None, **{**BASE, "data": {"a": "ሰላም", "b": 1}})
    assert a == b
    assert canonical_json({"a": "ሰላም"}) == '{"a":"ሰላም"}'


@pytest.mark.parametrize("prev", ["", "ABC", "0" * 63, "G" * 64, 123])
def test_bad_prev(prev: object) -> None:
    with pytest.raises(ValueError, match="prev"):
        audit_hash(prev, **BASE)  # type: ignore[arg-type]


@pytest.mark.parametrize("field", ["actor_type", "action", "entity"])
@pytest.mark.parametrize("value", ["", None, 5])
def test_required_text(field: str, value: object) -> None:
    with pytest.raises(ValueError, match=field):
        audit_hash(None, **{**BASE, field: value})


@pytest.mark.parametrize("field", ["actor_id", "entity_id", "ip"])
def test_optional_text_type(field: str) -> None:
    with pytest.raises(TypeError, match=field):
        audit_hash(None, **{**BASE, field: 7})


@pytest.mark.parametrize(
    "data",
    [{"x": 1.5}, {"x": [1, 2.0]}, {"x": {"y": float("nan")}}, {1: "a"}, {"x": (1, 2)}, {"x": {"y": {3: 1}}}],
)
def test_data_must_be_float_free_json(data: object) -> None:
    with pytest.raises(TypeError):
        audit_hash(None, **{**BASE, "data": data})


def test_data_must_be_a_dict() -> None:
    with pytest.raises(TypeError, match="dict"):
        audit_hash(None, **{**BASE, "data": ["a"]})


def test_require_json_accepts_nested_plain_json() -> None:
    require_json({"a": [1, "x", None, True, {"b": []}], "c": {}})


@pytest.mark.parametrize(
    "at", ["2026-11-20T09:15:00Z", "2026-11-20T09:15:00.123+00:00", "2026-13-40T00:00:00.000Z"]
)
def test_bad_at(at: str) -> None:
    with pytest.raises(ValueError, match="at_iso"):
        audit_hash(None, **{**BASE, "at_iso": at})
