"""B22a: the read body (`ReadIn`, plan D13), the inbox's cursor (D11) and the params' shape. B22f: a
CLAIM_UPDATE row takes only a claim row's status, a DEMO_CREDIT row only an integer amount above 0."""

from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.claims import ROW_STATUSES
from app.core.inbox import RETENTION_MS
from app.modules.notifications.inbox import (
    CURSOR_MAX_LEN,
    claim_update_row,
    cut_of,
    decode_cursor,
    demo_credit_row,
    encode_cursor,
)
from app.modules.notifications.schemas import NotificationParamsOut, ReadIn
from app.shared.errors import ProblemError

ID = "0190b5a8-0000-7000-8000-000000000001"
OTHER = "0190b5a8-0000-7000-8000-000000000002"
AT = datetime(2026, 12, 1, 17, 0, 12, 345000, tzinfo=UTC)


# ---------------------------------------------------------------- ReadIn
def test_ids_are_read() -> None:
    body = ReadIn.model_validate({"ids": [ID, OTHER]})
    assert body.ids == [uuid.UUID(ID), uuid.UUID(OTHER)] and body.up_to is None


def test_all_up_to_is_read() -> None:
    body = ReadIn.model_validate({"all": True, "upTo": ID})
    assert body.ids is None and body.mark_all is True and body.up_to == uuid.UUID(ID)


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"ids": []},
        {"ids": None},
        {"ids": [ID, ID]},  # uniqueItems
        {"ids": [str(uuid.UUID(int=n)) for n in range(101)]},  # maxItems 100
        {"ids": ["not-a-uuid"]},
        {"ids": [ID.replace("-", "")]},  # the contract's hyphenated form only
        {"ids": ID},
        {"all": True},
        {"upTo": ID},
        {"all": False, "upTo": ID},
        {"all": 1, "upTo": ID},  # a strict boolean: 1 equals True in Python
        {"all": 1.0, "upTo": ID},
        {"all": "true", "upTo": ID},
        {"all": None, "upTo": ID},
        {"all": True, "upTo": None},
        {"all": True, "upTo": ID, "ids": [ID]},  # a mix of the two shapes
        {"ids": [ID], "upTo": ID},
        {"ids": [ID], "extra": 1},
        {"up_to": ID, "all": True},  # camelCase only
    ],
)
def test_bodies_that_are_not_one_of_the_two_are_refused(raw: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ReadIn.model_validate(raw)


def test_the_schema_matches_the_contract() -> None:
    props = ReadIn.model_json_schema(by_alias=True)["properties"]
    assert set(props) == {"ids", "all", "upTo"}
    assert props["all"]["anyOf"][0] == {"type": "boolean", "const": True}


# ---------------------------------------------------------------- the cursor
@pytest.mark.parametrize("unread", [False, True])
def test_the_cursor_round_trips(unread: bool) -> None:
    cursor = encode_cursor(unread, AT, uuid.UUID(ID))
    assert len(cursor) <= CURSOR_MAX_LEN
    assert decode_cursor(unread, cursor) == (AT, uuid.UUID(ID))


def _raw(data: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


@pytest.mark.parametrize(
    "cursor",
    [
        encode_cursor(True, AT, uuid.UUID(ID)),  # from the other filter
        "not base64 !",
        _raw([1, 2]),
        _raw({"u": False, "c": "1", "i": ID}),
        _raw({"u": False, "c": 1.5, "i": ID}),
        _raw({"u": False, "c": True, "i": ID}),
        _raw({"u": False, "c": -1, "i": ID}),
        _raw({"u": False, "c": 10**15, "i": ID}),  # past 2100: no OverflowError → 500
        _raw({"u": False, "c": 1, "i": "x"}),
        _raw({"u": 0, "c": 1, "i": ID}),
        _raw({"c": 1, "i": ID}),
        _raw({"u": False, "c": 1, "i": ID, "x": 1}),  # exactly the three keys
        _raw({"u": False, "c": 1, "i": ID.replace("-", "")}),  # exactly the id's written form
        _raw({"u": False, "c": 1, "i": ID.upper()}),
        _raw({"u": False, "c": 1, "i": "{" + ID + "}"}),
        "A" * (CURSOR_MAX_LEN + 1),
        base64.urlsafe_b64encode(b"\xff\xfe").decode(),
    ],
)
def test_a_bad_cursor_is_422(cursor: str) -> None:
    with pytest.raises(ProblemError) as caught:
        decode_cursor(False, cursor)
    assert caught.value.status == 422 and caught.value.code == "VALIDATION"


def test_the_cut_is_90_days() -> None:
    assert (AT - cut_of(AT)).total_seconds() * 1000 == RETENTION_MS


# ---------------------------------------------------------------- params
def test_params_keep_only_what_was_stored() -> None:
    outbid = NotificationParamsOut.of({"handle": "Selam_42", "nextFeeSantim": None})
    assert outbid.model_dump(mode="json", by_alias=True, exclude_unset=True) == {
        "handle": "Selam_42",
        "nextFeeSantim": None,
    }
    assert NotificationParamsOut.of({}).model_dump(exclude_unset=True) == {}


def test_params_refuse_an_unknown_key() -> None:
    with pytest.raises(ValidationError):
        NotificationParamsOut.of({"phone": "+251911000000"})


# ---------------------------------------------------------------- B22f: CLAIM_UPDATE's status
@pytest.mark.parametrize("status", ["UNCLAIMED", "delivered", "", "+251911000000", "DELIVERED "])
async def test_a_claim_update_takes_only_a_claim_rows_status(status: str) -> None:
    """Refused before any statement (the connection is never touched): only a status literal reaches `params`,
    never UNCLAIMED (the award is PRIZE_WAITING's)."""
    assert status not in ROW_STATUSES
    with pytest.raises(ValueError, match="not a claim status"):
        await claim_update_row(None, uuid.UUID(ID), uuid.UUID(OTHER), status)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("amount", "error"), [(0, ValueError), (-500, ValueError), (500.0, TypeError), (True, TypeError)]
)
async def test_a_demo_credit_takes_only_an_amount_above_0(amount: object, error: type[Exception]) -> None:
    """Rule 1: the booked credit's integer santim, never a float, a bool or a debit; refused before any
    statement."""
    with pytest.raises(error):
        await demo_credit_row(None, uuid.UUID(ID), amount_santim=amount, ref_id=uuid.UUID(OTHER))  # type: ignore[arg-type]
