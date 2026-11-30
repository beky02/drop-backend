"""B23b: `MyDropStateOut` maps a `MyDrop` exactly: camelCase, `bids` always sent (`[]` when there are none),
each receipt the contract's six fields, ms UTC times, integer santim; and the generated schema holds `bids` as
required with `paidWith`'s two values (contract 0.13.31)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.money import Santim
from app.modules.registrations.schemas import MyBidReceiptOut, MyDropStateOut
from app.modules.registrations.service import BidReceipt, MyDrop, MyState

STATE = MyState(
    is_registered=True,
    entry_paid_santim=Santim(1_000),
    bids_used=2,
    spent_santim=Santim(1_500),
    next_bid_number=3,
    next_fee_santim=Santim(500),
    is_leader=False,
    max_bids=10,
)
FIRST = BidReceipt(
    bid_id=uuid.UUID("01900000-0000-7000-8000-000000000001"),
    seq=4,
    bid_number=1,
    fee_santim=Santim(200),
    paid_with="BALANCE",
    accepted_at=datetime(2026, 11, 30, 17, 52, 6, 120_456, tzinfo=UTC),
)
SECOND = BidReceipt(
    bid_id=uuid.UUID("01900000-0000-7000-8000-000000000002"),
    seq=9,
    bid_number=2,
    fee_santim=Santim(300),
    paid_with="BALANCE",
    accepted_at=datetime(2026, 11, 30, 17, 53, 0, tzinfo=UTC),
)


def _json(mine: MyDrop) -> dict[str, Any]:
    out: dict[str, Any] = MyDropStateOut.of(mine).model_dump(mode="json", by_alias=True)
    return out


def test_receipts_map_to_the_contracts_fields_in_order() -> None:
    body = _json(MyDrop(STATE, (FIRST, SECOND)))
    assert body["bids"] == [
        {
            "bidId": "01900000-0000-7000-8000-000000000001",
            "seq": 4,
            "bidNumber": 1,
            "feeSantim": 200,
            "paidWith": "BALANCE",
            "acceptedAt": "2026-11-30T17:52:06.120Z",
        },
        {
            "bidId": "01900000-0000-7000-8000-000000000002",
            "seq": 9,
            "bidNumber": 2,
            "feeSantim": 300,
            "paidWith": "BALANCE",
            "acceptedAt": "2026-11-30T17:53:00.000Z",
        },
    ]
    assert {k: v for k, v in body.items() if k != "bids"} == {
        "isRegistered": True,
        "entryPaidSantim": 1_000,
        "bidsUsed": 2,
        "spentSantim": 1_500,
        "nextBidNumber": 3,
        "nextFeeSantim": 500,
        "isLeader": False,
        "maxBids": 10,
    }


def test_santim_go_out_as_json_integers() -> None:
    """Ledger-money NIT 2: `200`, never `200.0` (`==` in Python can't tell them apart)."""
    text = MyDropStateOut.of(MyDrop(STATE, (FIRST,))).model_dump_json(by_alias=True)
    assert '"feeSantim":200,' in text and '"spentSantim":1500,' in text


def test_no_receipts_is_an_empty_list_never_left_out() -> None:
    assert _json(MyDrop(STATE, ()))["bids"] == []


def test_an_old_token_receipt_is_served_as_stored() -> None:
    token = BidReceipt(FIRST.bid_id, 1, 1, Santim(200), "FREE_TOKEN", FIRST.accepted_at)
    (receipt,) = _json(MyDrop(STATE, (token,)))["bids"]
    assert (receipt["paidWith"], receipt["feeSantim"]) == ("FREE_TOKEN", 200)


def test_the_generated_schema_matches_the_contracts_shape() -> None:
    state = MyDropStateOut.model_json_schema(by_alias=True)
    assert "bids" in state["required"]
    receipt = MyBidReceiptOut.model_json_schema(by_alias=True)
    assert set(receipt["required"]) == {"bidId", "seq", "bidNumber", "feeSantim", "paidWith", "acceptedAt"}
    assert receipt["additionalProperties"] is False
    assert receipt["properties"]["paidWith"]["enum"] == ["BALANCE", "FREE_TOKEN"]
