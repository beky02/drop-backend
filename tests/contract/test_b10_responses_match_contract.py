"""B10 vs the contract beyond path drift (the B05–B07 approach): every status of the award and call-desk
routes validates against the schema the contract declares for it (ms UTC times, listed codes), and the request
schemas accept and refuse the same bodies as the code."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text

from tests._api import ApiRig
from tests._claims import PHONE, PROOF, SLOT, Awarded, attempt, awarded_drop, claim, claims_rig, patch
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet
from tests.contract.test_b05_responses_match_contract import _request_schema, _validator, check

pytestmark = pytest.mark.slow
GET_AWARD, CLAIM, CALLBACK = "/awards/{dropId}", "/awards/{dropId}/claim", "/awards/{dropId}/callback"
QUEUE, ATTEMPTS, PATCH = "/admin/claims", "/admin/claims/{dropId}/attempts", "/admin/claims/{dropId}"


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def test_b10_bodies_match_contract(rig: ApiRig, contract: dict[str, Any], clean_db: DbUrls) -> None:
    seen: set[str] = set()
    c = rig.client
    won = await awarded_drop(rig, losers=1)
    other = won.losers[0]
    admin = rig.admin_headers

    # the winner's side
    check(contract, "GET", GET_AWARD, await c.get(won.url(), headers=won.winner.headers()), seen)  # UNCLAIMED
    check(contract, "GET", GET_AWARD, await c.get(won.url()), seen)  # 401
    check(contract, "GET", GET_AWARD, await c.get(won.url(), headers=other.headers()), seen)  # 403
    check(contract, "GET", GET_AWARD, await c.get("/v1/awards/nope", headers=won.winner.headers()), seen)
    key = uuid.uuid4()
    for _ in range(2):  # 200 and its replay
        check(contract, "POST", CLAIM, await claim(rig, won, key=key), seen)
    check(contract, "POST", CLAIM, await c.post(won.url("/claim"), json={"contactPhone": PHONE}), seen)  # 401
    check(
        contract,
        "POST",
        CLAIM,
        await c.post(won.url("/claim"), json={"contactPhone": PHONE}, headers=other.headers()),
        seen,
    )  # 403
    check(
        contract,
        "POST",
        CLAIM,
        await c.post(won.url("/claim"), json={"contactPhone": "0911"}, headers=won.winner.headers()),
        seen,
    )  # 422
    check(contract, "POST", CALLBACK, await c.post(won.url("/callback"), headers=won.winner.headers()), seen)
    check(
        contract, "POST", CALLBACK, await c.post(won.url("/callback"), headers=other.headers()), seen
    )  # 403
    check(
        contract,
        "POST",
        CALLBACK,
        await c.post(won.url("/callback"), headers=won.winner.headers(key="not-a-uuid")),
        seen,
    )

    # the call desk
    check(contract, "GET", QUEUE, await c.get("/v1/admin/claims", headers=admin("OPS")), seen)
    check(contract, "GET", QUEUE, await c.get("/v1/admin/claims"), seen)  # 401
    check(contract, "GET", QUEUE, await c.get("/v1/admin/claims", headers=admin("FINANCE")), seen)  # 403
    attempts = f"/v1/admin/claims/{won.drop_id}/attempts"
    check(
        contract,
        "POST",
        ATTEMPTS,
        await c.post(attempts, json={"outcome": "BUSY"}, headers=admin("SUPPORT")),
        seen,
    )
    check(contract, "POST", ATTEMPTS, await c.post(attempts, json={"outcome": "BUSY"}), seen)  # 401
    check(
        contract,
        "POST",
        ATTEMPTS,
        await c.post(attempts, json={"outcome": "BUSY"}, headers=admin("ADMIN")),
        seen,
    )
    check(
        contract, "POST", ATTEMPTS, await c.post(attempts, json={"outcome": "LOST"}, headers=admin()), seen
    )  # 422
    unknown = f"/v1/admin/claims/{uuid.uuid4()}"
    check(
        contract,
        "POST",
        ATTEMPTS,
        await c.post(f"{unknown}/attempts", json={"outcome": "BUSY"}, headers=admin()),
        seen,
    )
    fresh = await awarded_drop(rig, losers=0, prefix="Fresh")
    check(
        contract,
        "POST",
        ATTEMPTS,
        await c.post(f"/v1/admin/claims/{fresh.drop_id}/attempts", json={"outcome": "BUSY"}, headers=admin()),
        seen,
    )  # 409: UNCLAIMED
    path = f"/v1/admin/claims/{won.drop_id}"
    check(
        contract,
        "PATCH",
        PATCH,
        await c.patch(path, json={"status": "OUT_FOR_DELIVERY"}, headers=admin()),
        seen,
    )  # FLAG_OFF
    check(
        contract,
        "PATCH",
        PATCH,
        await c.patch(path, json={"status": "DELIVERY_AGREED", "agreedSlot": SLOT}, headers=admin()),
        seen,
    )  # 409: nobody reached
    await attempt(rig, won, "REACHED")
    check(
        contract,
        "PATCH",
        PATCH,
        await c.patch(path, json={"status": "DELIVERY_AGREED", "agreedSlot": SLOT}, headers=admin()),
        seen,
    )  # 200
    check(
        contract, "PATCH", PATCH, await c.patch(path, json={"status": "DELIVERED"}, headers=admin()), seen
    )  # 422
    check(
        contract,
        "PATCH",
        PATCH,
        await c.patch(path, json={"status": "OUT_FOR_DELIVERY"}, headers=admin("SUPPORT")),
        seen,
    )
    check(
        contract,
        "PATCH",
        PATCH,
        await c.patch(unknown, json={"status": "FORFEITED", "reason": "no such drop"}, headers=admin()),
        seen,
    )
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    await patch(rig, won, {"status": "OUT_FOR_DELIVERY"})
    done = await c.patch(path, json={"status": "DELIVERED", "proof": PROOF}, headers=admin())
    check(contract, "PATCH", PATCH, done, seen)
    check(contract, "GET", GET_AWARD, await c.get(won.url(), headers=won.winner.headers()), seen)  # DELIVERED
    check(contract, "POST", CLAIM, await claim(rig, won), seen)  # 409
    check(
        contract, "POST", CALLBACK, await c.post(won.url("/callback"), headers=won.winner.headers()), seen
    )  # 409

    # 503: the claim waits on the drop's lock longer than its lock timeout
    busy_drop = await awarded_drop(rig, losers=0, prefix="Busy")
    async with rig.engine.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": busy_drop.drop_id})
        busy = await claim(rig, busy_drop)
        await holder.rollback()
    check(contract, "POST", CLAIM, busy, seen)
    assert busy.status_code == 503 and int(busy.headers["Retry-After"]) >= 1

    expected = {
        *(f"GET {GET_AWARD} {n}" for n in (200, 401, 403, 422)),
        *(f"POST {CLAIM} {n}" for n in (200, 401, 403, 409, 422, 503)),
        *(f"POST {CALLBACK} {n}" for n in (200, 403, 409, 422)),
        *(f"GET {QUEUE} {n}" for n in (200, 401, 403)),
        *(f"POST {ATTEMPTS} {n}" for n in (200, 401, 403, 404, 409, 422)),
        *(f"PATCH {PATCH} {n}" for n in (200, 403, 404, 409, 422)),
        f"PATCH {PATCH} 409 FLAG_OFF",
        f"PATCH {PATCH} 409 INVALID_STATE",
    }
    assert expected <= seen, expected - seen


async def _won_with_claim(rig: ApiRig) -> Awarded:
    won = await awarded_drop(rig, losers=0, prefix="Schema")
    assert (await claim(rig, won)).status_code == 200
    return won


@pytest.mark.parametrize(
    ("method", "path", "bodies"),
    [
        (
            "POST",
            CLAIM,
            [
                {"contactPhone": PHONE},
                {"contactPhone": "+251711223344"},
                {"contactPhone": "+251811223344"},
                {"contactPhone": "0911223344"},
                {"contactPhone": 251911223344},
                {"contactPhone": PHONE, "recipientName": "X"},
                {},
            ],
        ),
        (
            "POST",
            ATTEMPTS,
            [
                {"outcome": "BUSY"},
                {"outcome": "BUSY", "note": "try after lunch"},
                {"outcome": "BUSY", "note": ""},
                {"outcome": "BUSY", "note": "x" * 501},
                {"outcome": "HUNG_UP"},
                {"outcome": "BUSY", "extra": 1},
                {},
            ],
        ),
        (
            "PATCH",
            PATCH,
            [
                {"status": "FORFEITED", "reason": "winner declined it"},
                {"status": "FORFEITED", "reason": "no"},
                {"status": "SHIPPED"},
                {"status": "FORFEITED", "reason": "winner declined it", "extra": 1},
                {
                    "status": "FORFEITED",
                    "reason": "winner declined it",
                    "proof": {"photoUrl": "https://x.et/p"},
                },
                {},
            ],
        ),
    ],
)
async def test_b10_request_schemas_match_code(
    rig: ApiRig, contract: dict[str, Any], method: str, path: str, bodies: list[Any]
) -> None:
    """Bodies the schema alone can judge (types, enums, patterns, lengths, unknown fields). The rules across
    fields of `PATCH` (which field comes with which status) are in the operation's description."""
    validator = _validator(contract, _request_schema(contract, method, path))
    for body in bodies:
        won = await _won_with_claim(rig)
        if path == CLAIM:
            resp = await rig.client.post(won.url("/claim"), json=body, headers=won.winner.headers())
        elif path == ATTEMPTS:
            resp = await rig.client.post(
                f"/v1/admin/claims/{won.drop_id}/attempts", json=body, headers=rig.admin_headers()
            )
        else:
            resp = await rig.client.patch(
                f"/v1/admin/claims/{won.drop_id}", json=body, headers=rig.admin_headers()
            )
        assert validator.is_valid(body) == (resp.status_code != 422), (
            path,
            body,
            resp.status_code,
            resp.text,
        )
