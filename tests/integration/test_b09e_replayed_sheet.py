"""B09e R9-A: a replayed top-up hands out its stored sheet only if it is payable and allowed now.

CLAUDE.md rule 5's one exception, for `telebirrPayload` only: the rest of the stored answer replays as it was.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest

from app.modules.topups import service
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ports import CreateOrderRequest, OrderPayload
from tests._db import set_test_flags
from tests._payments import PayRig
from tests.contract.test_b09_responses_match_contract import strictly
from tests.integration.test_b09_review_sheets import _forbid

pytestmark = pytest.mark.slow

NOT_NOW = ("flag", "break", "excluded", "final", "cap", "expiry", "30days", "paid", "failed")


async def _created(pay: PayRig) -> tuple[dict[str, Any], uuid.UUID, uuid.UUID, dict[str, Any]]:
    session, user = await pay.user()
    key = uuid.uuid4()
    resp = await pay.topup(session, 5000, key)
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    assert body["telebirrPayload"] is not None
    return session, user, key, body


async def _no_longer(pay: PayRig, user: uuid.UUID, order: uuid.UUID, case: str) -> None:
    if case == "expiry":
        await pay.age_order(order, 15 * 60 + 1)
    elif case == "30days":
        await pay.age_order(order, 30 * 24 * 3600)
    elif case in ("paid", "failed"):
        assert (await pay.pay(order, "success" if case == "paid" else "fail")).status_code == 200
    else:
        columns = {"break": "break_until", "excluded": "excluded_until"}
        await _forbid(pay, user, columns.get(case, case))


async def _stored(pay: PayRig, user: uuid.UUID) -> list[Any]:
    sql = "SELECT key, status_code, response_json FROM idempotency_keys WHERE user_id = :u ORDER BY key"
    rows = await pay.rows(sql, u=user)
    return [(r.key, r.status_code, json.dumps(r.response_json, sort_keys=True)) for r in rows]


@pytest.mark.parametrize("case", NOT_NOW)
async def test_replay_sheet_follows_the_rules(pay: PayRig, case: str) -> None:
    session, user, key, first = await _created(pay)
    await _no_longer(pay, user, uuid.UUID(first["id"]), case)
    again = await pay.topup(session, 5000, key)
    assert (again.status_code, again.json()) == (201, {**first, "telebirrPayload": None})


async def test_replay_keeps_the_sheet_while_allowed(pay: PayRig) -> None:
    """Its own amount doesn't count against its room, also when another open order takes all the rest."""
    session, _ = await pay.user()
    key = uuid.uuid4()
    first = await pay.topup(session, 50_000, key)
    await pay.order(session, 50_000)
    assert (await pay.wallet(session))["topupRoomSantim"] == 0
    again = await pay.topup(session, 50_000, key)
    assert (again.status_code, again.json()) == (201, first.json())


@pytest.mark.parametrize("allowed", [True, False], ids=["allowed", "not-allowed"])
async def test_replay_changes_nothing_stored(pay: PayRig, allowed: bool) -> None:
    session, user, key, _ = await _created(pay)
    if not allowed:
        await set_test_flags(pay.urls, TOPUP_ENABLED=False)
    before = await _stored(pay, user)
    asked: list[CreateOrderRequest] = []
    adapter = pay.api.telebirr.adapter
    adapter.create_order = asked.append  # type: ignore[method-assign,assignment]
    assert (await pay.topup(session, 5000, key)).status_code == 201
    assert asked == []  # telebirr isn't asked
    assert await _stored(pay, user) == before
    assert await pay.count("SELECT count(*) FROM topup_orders") == 1


async def test_sheet_is_back_when_allowed_again(pay: PayRig) -> None:
    session, _, key, first = await _created(pay)
    await set_test_flags(pay.urls, TOPUP_ENABLED=False)
    assert (await pay.topup(session, 5000, key)).json()["telebirrPayload"] is None
    await set_test_flags(pay.urls, TOPUP_ENABLED=True)
    assert (await pay.topup(session, 5000, key)).json() == first


async def test_replay_after_the_call_is_checked_too(pay: PayRig) -> None:
    """The second replay point: a retry finished while this request was out at telebirr."""
    session, _ = await pay.user()
    key = uuid.uuid4()
    adapter = pay.api.telebirr.adapter
    real = adapter.create_order
    finished: list[dict[str, Any]] = []

    async def overtaken(request: CreateOrderRequest) -> OrderPayload:
        payload = await real(request)
        adapter.create_order = real  # type: ignore[method-assign]
        finished.append((await pay.topup(session, 5000, key)).json())
        await set_test_flags(pay.urls, TOPUP_ENABLED=False)
        return payload

    adapter.create_order = overtaken  # type: ignore[method-assign]
    resp = await pay.topup(session, 5000, key)
    assert finished[0]["telebirrPayload"] is not None
    assert (resp.status_code, resp.json()) == (201, {**finished[0], "telebirrPayload": None})


async def test_a_check_that_fails_is_not_a_null(pay: PayRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only a rule's 409 means "no sheet": busy stays 503, so the client retries."""
    session, _, key, _ = await _created(pay)

    async def busy(*_: object) -> None:
        raise ProblemError(ErrorCode.INTERNAL, 503, retry_after=1)

    monkeypatch.setattr(service, "assert_can_play", busy)
    assert (await pay.topup(session, 5000, key)).status_code == 503


async def test_null_replay_matches_contract(pay: PayRig, contract: dict[str, Any]) -> None:
    session, _, key, _ = await _created(pay)
    await set_test_flags(pay.urls, TOPUP_ENABLED=False)
    again = await pay.topup(session, 5000, key)
    strictly(contract, "POST", "/wallet/topups", again, set())
    assert again.json()["telebirrPayload"] is None
