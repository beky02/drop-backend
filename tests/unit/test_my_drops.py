"""B22b: My drops' cursor (plan D10) and the claim-status rule My drops shares with the claim
(`claim_status`).

The route, its order and its rows are in `tests/integration/test_my_drops_api.py`.
"""

from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, datetime

import pytest

from app.modules.claims.interface import claim_status
from app.modules.users.my_drops import CURSOR_MAX_LEN, After, Tab, decode_cursor, encode_cursor
from app.shared.errors import ProblemError

ID = "0190b5a8-0000-7000-8000-000000000001"
AT = datetime(2026, 12, 1, 17, 0, 12, 345000, tzinfo=UTC)


# ---------------------------------------------------------------- the cursor
@pytest.mark.parametrize(
    ("tab", "after"),
    [
        ("active", After(0, AT, uuid.UUID(ID))),
        ("active", After(1, AT, uuid.UUID(ID))),
        ("finished", After(0, AT, uuid.UUID(ID))),
    ],
)
def test_cursor_round_trips(tab: Tab, after: After) -> None:
    cursor = encode_cursor(tab, after)
    assert len(cursor) <= CURSOR_MAX_LEN
    assert decode_cursor(tab, cursor) == after


def _raw(data: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


MS = 1_764_608_412_345


@pytest.mark.parametrize(
    ("tab", "cursor"),
    [
        ("finished", encode_cursor("active", After(0, AT, uuid.UUID(ID)))),  # from the other tab
        ("active", encode_cursor("finished", After(0, AT, uuid.UUID(ID)))),
        ("active", _raw({"t": "f", "m": MS, "i": ID, "r": 0})),  # the other tab's letter
        ("finished", _raw({"t": "f", "m": MS, "i": ID, "r": 0})),  # a rank in a finished cursor
        ("active", _raw({"t": "a", "m": MS, "i": ID})),  # no rank in an active one
        ("active", "not base64 !"),
        ("active", _raw([1, 2])),
        ("finished", _raw({"t": "f", "m": "1", "i": ID})),
        ("finished", _raw({"t": "f", "m": 1.5, "i": ID})),
        ("finished", _raw({"t": "f", "m": True, "i": ID})),
        ("finished", _raw({"t": "f", "m": -1, "i": ID})),
        ("finished", _raw({"t": "f", "m": 10**15, "i": ID})),  # past 2100: no OverflowError → 500
        ("finished", _raw({"t": "f", "m": MS, "i": "x"})),
        ("finished", _raw({"t": "f", "m": MS, "i": ID.replace("-", "")})),  # exactly the written form
        ("finished", _raw({"t": "f", "m": MS, "i": ID, "x": 1})),  # exactly its keys
        ("active", _raw({"t": "a", "m": MS, "i": ID, "r": 2})),
        ("active", _raw({"t": "a", "m": MS, "i": ID, "r": True})),
        ("active", _raw({"t": "a", "m": MS, "i": ID, "r": "0"})),
        ("finished", "A" * (CURSOR_MAX_LEN + 1)),
    ],
)
def test_a_bad_cursor_is_refused(tab: Tab, cursor: str) -> None:
    with pytest.raises(ProblemError) as caught:
        decode_cursor(tab, cursor)
    assert caught.value.status == 422 and caught.value.code == "VALIDATION"


# ---------------------------------------------------------------- the claim's status
@pytest.mark.parametrize(
    ("stored", "fulfilment", "status"),
    [
        (None, "UNCLAIMED", "UNCLAIMED"),  # won, no claim row yet
        (None, "FORFEITED", "FORFEITED"),  # forfeited unclaimed (the 14-day job)
        ("DETAILS_CONFIRMED", "UNCLAIMED", "DETAILS_CONFIRMED"),  # the claim row decides once there is one
        ("DELIVERED", "DELIVERED", "DELIVERED"),
        ("FORFEITED", "FORFEITED", "FORFEITED"),
    ],
)
def test_claim_status_rule(stored: str | None, fulfilment: str, status: str) -> None:
    assert claim_status(stored, fulfilment) == status
