"""B10 criteria 2 and 4 (the call desk): `GET /admin/claims`, `POST …/attempts`, `PATCH …`.

Contact phones are for OPS and SUPPORT only (criterion 4); the claim state machine on the call desk's side,
the 2 h rule and its G7 notice, the full path to DELIVERED (criterion 2).
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
import structlog
from sqlalchemy import text

from app.shared.logging import configure_logging, get_logger
from tests._api import ApiRig
from tests._bidders import live_drop
from tests._claims import (
    OTHER,
    PHONE,
    PROOF,
    SLOT,
    Awarded,
    attempt,
    attempt_raw,
    attempts_back,
    awarded_drop,
    callback,
    claim,
    claim_audit,
    claims_rig,
    counts,
    deadline_passed,
    patch,
    patch_raw,
    superuser_sql,
)
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet
from tests._notify import invariants_clean

pytestmark = pytest.mark.slow


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url, push_mode="mock") as api:
        yield api


@pytest.fixture
async def won(rig: ApiRig) -> Awarded:
    awarded = await awarded_drop(rig, losers=1)
    assert (await claim(rig, awarded)).status_code == 200
    return awarded


async def _status(rig: ApiRig, won: Awarded) -> tuple[str | None, str, str]:
    async with rig.engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT c.status AS claim, a.fulfilment_status AS award, d.status AS drop FROM drops d "
                    "JOIN awards a ON a.drop_id = d.id LEFT JOIN prize_claims c ON c.drop_id = d.id "
                    "WHERE d.id = :d"
                ),
                {"d": won.drop_id},
            )
        ).one()
    return row.claim, row.award, row.drop


async def _notices(rig: ApiRig, won: Awarded) -> list[Any]:
    async with rig.engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT user_id, kind, channel, ref_id, params FROM notifications "
                "WHERE drop_id = :d ORDER BY id"
            ),
            {"d": won.drop_id},
        )
        return list(rows)


# ---------------------------------------------------------------- criterion 4: roles
@pytest.mark.parametrize("role", ["OPS", "SUPPORT"])
async def test_queue_roles(rig: ApiRig, won: Awarded, role: str) -> None:
    resp = await rig.client.get("/v1/admin/claims", headers=rig.admin_headers(role))
    assert resp.status_code == 200, resp.text
    [row] = resp.json()
    assert row["dropId"] == str(won.drop_id) and row["contactPhone"] == PHONE
    assert row["winnerHandle"] == won.winner.handle and row["status"] == "DETAILS_CONFIRMED"
    assert row["overdue"] is False and row["attempts"] == 0


@pytest.mark.parametrize("role", ["ADMIN", "FINANCE", "COMPLIANCE"])
async def test_queue_roles_403(rig: ApiRig, won: Awarded, role: str) -> None:
    before = await counts(rig.engine)
    resp = await rig.client.get("/v1/admin/claims", headers=rig.admin_headers(role))
    assert resp.status_code == 403
    assert PHONE not in resp.text
    assert (await attempt_raw(rig, won, "REACHED", role)).status_code == 403
    assert (
        await patch_raw(rig, won, {"status": "FORFEITED", "reason": "not allowed"}, role)
    ).status_code == 403
    assert await counts(rig.engine) == before


async def test_support_can_call_but_not_patch(rig: ApiRig, won: Awarded) -> None:
    assert (await attempt_raw(rig, won, "REACHED", "SUPPORT")).status_code == 200
    resp = await patch_raw(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT}, "SUPPORT")
    assert resp.status_code == 403  # plan D4: delivery and forfeit are OPS only


async def test_user_token_on_admin_route_401(rig: ApiRig, won: Awarded) -> None:
    assert (await rig.client.get("/v1/admin/claims", headers=won.winner.headers())).status_code == 401


async def test_contact_phone_not_in_audit_outbox_notifications_or_logs(
    rig: ApiRig, won: Awarded, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("DEBUG", json=True)
    capsys.readouterr()
    get_logger("test").debug("b10_flow_start")
    assert (await claim(rig, won, OTHER)).status_code == 200
    await attempt(rig, won, "NO_ANSWER")
    await attempt(rig, won, "WRONG_NUMBER")  # UNREACHABLE: the G7 notice is queued
    assert (await callback(rig, won)).status_code == 200
    await attempt(rig, won, "REACHED")
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    await rig.client.get("/v1/admin/claims", headers=rig.admin_headers("OPS"))
    await rig.client.get(won.url(), headers=won.winner.headers())
    structlog.reset_defaults()
    out = capsys.readouterr().out
    async with rig.engine.connect() as conn:
        msisdn = (
            await conn.execute(text("SELECT msisdn FROM users WHERE id = :u"), {"u": won.winner.user_id})
        ).scalar_one()
        name = (
            await conn.execute(
                text("SELECT display_name FROM users WHERE id = :u"), {"u": won.winner.user_id}
            )
        ).scalar_one()
        stored = [
            json.dumps(r[0]) if not isinstance(r[0], str) else r[0]
            for q in (
                "SELECT data FROM audit_log",
                "SELECT payload FROM outbox",
                "SELECT params FROM notifications",
                # Idempotency-Key tables are append-only: the purge can't reach them (security review H1/H2)
                "SELECT response_json FROM idempotency_keys",
                "SELECT response_json FROM admin_idempotency_keys",
            )
            for r in await conn.execute(text(q))
        ]
    secrets = [PHONE, OTHER, msisdn, PHONE[4:], OTHER[4:], str(msisdn)[4:], name, SLOT["place"]]
    for secret in secrets:
        assert secret not in out, f"{secret!r} logged"
        for blob in stored:
            assert secret not in blob, f"{secret!r} stored in {blob}"


# ---------------------------------------------------------------- the queue
async def test_queue_order_and_contents(rig: ApiRig, clean_db: DbUrls) -> None:
    drops = [await awarded_drop(rig, losers=0, prefix=f"Q{i}") for i in range(4)]
    unclaimed = await awarded_drop(rig, losers=0, prefix="Unclaimed")
    for d in drops:
        assert (await claim(rig, d)).status_code == 200
    callback_drop, confirmed, calling, overdue = drops
    await attempt(rig, callback_drop, "WRONG_NUMBER")
    assert (await callback(rig, callback_drop)).status_code == 200
    await attempt(rig, calling, "BUSY")
    await attempt(rig, overdue, "BUSY")
    await deadline_passed(clean_db.admin, overdue.drop_id)
    rows = (await rig.client.get("/v1/admin/claims", headers=rig.admin_headers("SUPPORT"))).json()
    assert [(r["dropId"], r["status"]) for r in rows] == [
        (str(callback_drop.drop_id), "CALLBACK_REQUESTED"),
        (str(confirmed.drop_id), "DETAILS_CONFIRMED"),
        (str(overdue.drop_id), "CALLING"),  # its deadline is the earliest
        (str(calling.drop_id), "CALLING"),
    ]
    assert str(unclaimed.drop_id) not in {r["dropId"] for r in rows}  # nobody to call yet
    by_id = {r["dropId"]: r for r in rows}
    assert by_id[str(overdue.drop_id)]["overdue"] is True and by_id[str(calling.drop_id)]["overdue"] is False
    assert by_id[str(calling.drop_id)]["attempts"] == 1 and by_id[str(calling.drop_id)]["lastAttemptAt"]


# ---------------------------------------------------------------- attempts and the 2 h rule
async def test_attempt_logged_with_agent(rig: ApiRig, won: Awarded) -> None:
    agent = uuid.UUID("0190c5a0-0000-7000-8000-0000000000c1")
    resp = await rig.client.post(
        f"/v1/admin/claims/{won.drop_id}/attempts",
        json={"outcome": "BUSY", "note": "line busy, try after lunch"},
        headers=rig.admin_headers("SUPPORT", sub=agent),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "CALLING" and resp.json()["attempts"] == 1
    async with rig.engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT * FROM claim_contact_attempts WHERE drop_id = :d"), {"d": won.drop_id}
            )
        ).one()
    assert (row.agent_id, row.outcome, row.note) == (agent, "BUSY", "line busy, try after lunch")
    audit = await claim_audit(rig.engine, won.drop_id)
    assert (audit[-1].actor_type, audit[-1].actor_id, audit[-1].action) == (
        "ADMIN",
        agent,
        "claim.attempt_logged",
    )
    assert audit[-1].data == {"outcome": "BUSY", "from": "DETAILS_CONFIRMED", "to": "CALLING"}


@pytest.mark.parametrize(
    "note",
    [
        "call 0911223344 instead",
        "+251 911 223 344",
        "email me at a@b.et",
        "0911O234567",  # a letter for a digit (security review L3)
        "\u1369\u136a\u136b\u136c\u136d\u136e\u136f\u1370\u1371",  # Ethiopic numerals
        "",
        "x" * 501,
    ],
)
async def test_note_with_personal_data_422(rig: ApiRig, won: Awarded, note: str) -> None:
    before = await counts(rig.engine)
    resp = await attempt_raw(rig, won, "BUSY", note=note)
    assert resp.status_code == 422, resp.text
    assert await counts(rig.engine) == before


async def test_second_no_answer_2h_later_unreachable_and_sms(
    rig: ApiRig, won: Awarded, clean_db: DbUrls
) -> None:
    first = await attempt(rig, won, "NO_ANSWER")
    assert first["status"] == "CALLING"
    await attempts_back(clean_db.admin, won.drop_id, timedelta(hours=2))
    second = await attempt(rig, won, "NO_ANSWER")
    assert second["status"] == "UNREACHABLE" and second["attempts"] == 2
    notices = await _notices(rig, won)
    assert {(n.user_id, n.kind, n.channel) for n in notices} == {
        (won.winner.user_id, "CLAIM_UNREACHABLE", "SMS"),
        (won.winner.user_id, "CLAIM_UNREACHABLE", "PUSH"),
    }
    # a third unanswered call in the same round is logged, and no second notice is queued
    third = await attempt(rig, won, "NO_ANSWER")
    assert third["status"] == "UNREACHABLE" and len(await _notices(rig, won)) == 2


async def test_second_no_answer_under_2h_stays_calling(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    await attempt(rig, won, "NO_ANSWER")
    await attempts_back(clean_db.admin, won.drop_id, timedelta(hours=1, minutes=59))
    assert (await attempt(rig, won, "NO_ANSWER"))["status"] == "CALLING"
    assert await _notices(rig, won) == []


async def test_unreachable_notice_once_per_round(rig: ApiRig, won: Awarded) -> None:
    await attempt(rig, won, "WRONG_NUMBER")
    assert (await claim(rig, won, OTHER)).json()["status"] == "CALLBACK_REQUESTED"  # a new round
    await attempt(rig, won, "WRONG_NUMBER")
    rounds = {n.ref_id for n in await _notices(rig, won)}
    assert len(rounds) == 2  # one G7 notice per round, to the account's own number (the SMS row's user)


# ---------------------------------------------------------------- PATCH
async def test_full_happy_path(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    await attempt(rig, won, "NO_ANSWER")
    await attempts_back(clean_db.admin, won.drop_id, timedelta(hours=2, minutes=1))
    assert (await attempt(rig, won, "NO_ANSWER"))["status"] == "UNREACHABLE"
    assert (await callback(rig, won)).json()["status"] == "CALLBACK_REQUESTED"
    assert (await attempt(rig, won, "REACHED"))["status"] == "CALLING"
    agreed = await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    assert agreed["agreedSlot"] == SLOT
    assert (await patch(rig, won, {"status": "OUT_FOR_DELIVERY"}))["status"] == "OUT_FOR_DELIVERY"
    done = await patch(rig, won, {"status": "DELIVERED", "proof": PROOF})
    assert done["status"] == "DELIVERED" and done["deliveredAt"] is not None
    assert await _status(rig, won) == ("DELIVERED", "FULFILLED", "FULFILLED")
    actions = [(a.actor_type, a.action, a.data.get("to")) for a in await claim_audit(rig.engine, won.drop_id)]
    assert actions == [
        ("USER", "claim.details_confirmed", "DETAILS_CONFIRMED"),
        ("ADMIN", "claim.attempt_logged", "CALLING"),
        ("ADMIN", "claim.attempt_logged", "UNREACHABLE"),
        ("USER", "claim.callback_requested", "CALLBACK_REQUESTED"),
        ("ADMIN", "claim.attempt_logged", "CALLING"),
        ("ADMIN", "claim.updated", "DELIVERY_AGREED"),
        ("ADMIN", "claim.updated", "OUT_FOR_DELIVERY"),
        ("ADMIN", "claim.updated", "DELIVERED"),
    ]
    winner_view = (await rig.client.get(won.url(), headers=won.winner.headers())).json()
    assert winner_view["status"] == "DELIVERED" and winner_view["attempts"] == 3
    await invariants_clean(clean_db)


@pytest.mark.parametrize(
    ("setup", "body"),
    [
        ("calling_busy", {"status": "DELIVERY_AGREED", "agreedSlot": SLOT}),  # nobody reached
        ("details", {"status": "DELIVERY_AGREED", "agreedSlot": SLOT}),
        ("calling_reached", {"status": "OUT_FOR_DELIVERY"}),
        ("agreed", {"status": "DELIVERED", "proof": PROOF}),
        ("delivered", {"status": "FORFEITED", "reason": "too late for that"}),
        ("forfeited", {"status": "DELIVERY_AGREED", "agreedSlot": SLOT}),
    ],
)
async def test_illegal_admin_transitions_409(
    rig: ApiRig, won: Awarded, clean_db: DbUrls, setup: str, body: dict[str, Any]
) -> None:
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    if setup == "calling_busy":
        await attempt(rig, won, "BUSY")
    if setup in ("calling_reached", "agreed", "delivered"):
        await attempt(rig, won, "REACHED")
    if setup in ("agreed", "delivered"):
        await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    if setup == "delivered":
        await patch(rig, won, {"status": "OUT_FOR_DELIVERY"})
        await patch(rig, won, {"status": "DELIVERED", "proof": PROOF})
    if setup == "forfeited":
        await patch(rig, won, {"status": "FORFEITED", "reason": "winner declined the prize"})
    before = await counts(rig.engine)
    resp = await patch_raw(rig, won, body)
    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "INVALID_STATE"
    assert await counts(rig.engine) == before


@pytest.mark.parametrize("setup", ["unclaimed", "forfeited"])
async def test_attempt_refused_409(rig: ApiRig, clean_db: DbUrls, setup: str) -> None:
    fresh = await awarded_drop(rig, losers=0, prefix="Fresh")
    if setup == "forfeited":
        await patch(rig, fresh, {"status": "FORFEITED", "reason": "winner is on the staff list"})
    resp = await attempt_raw(rig, fresh, "REACHED")
    assert resp.status_code == 409 and resp.json()["code"] == "INVALID_STATE"


async def test_no_award_404(rig: ApiRig) -> None:
    unknown = uuid.uuid4()
    resp = await rig.client.post(
        f"/v1/admin/claims/{unknown}/attempts", json={"outcome": "BUSY"}, headers=rig.admin_headers()
    )
    assert resp.status_code == 404
    resp = await rig.client.patch(
        f"/v1/admin/claims/{unknown}",
        json={"status": "FORFEITED", "reason": "no such drop here"},
        headers=rig.admin_headers(),
    )
    assert resp.status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"status": "DELIVERY_AGREED"},
        {"status": "DELIVERY_AGREED", "agreedSlot": SLOT, "reason": "extra"},
        {"status": "DELIVERY_AGREED", "agreedSlot": {"at": "2026-12-01T10:00:00Z"}},
        {"status": "DELIVERY_AGREED", "agreedSlot": {"at": "tomorrow", "place": "Bole"}},
        {"status": "DELIVERY_AGREED", "agreedSlot": None},
        {"status": "OUT_FOR_DELIVERY", "agreedSlot": SLOT},
        {"status": "DELIVERED"},
        {"status": "DELIVERED", "proof": {"photoUrl": "http://cdn.example/p.jpg", "idChecked": True}},
        {"status": "DELIVERED", "proof": {"photoUrl": "https://cdn.example/p.jpg", "idChecked": False}},
        {"status": "FORFEITED"},
        {"status": "FORFEITED", "reason": "call 0911223344"},
        {"status": "FORFEITED", "reason": "no"},
        {"status": "CALLING"},
        {},
    ],
)
async def test_patch_requires_slot_proof_reason(rig: ApiRig, won: Awarded, body: dict[str, Any]) -> None:
    before = await counts(rig.engine)
    resp = await patch_raw(rig, won, body)
    assert resp.status_code == 422, (body, resp.text)
    assert await counts(rig.engine) == before


async def test_shipping_needs_the_fulfilment_flag(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    await attempt(rig, won, "REACHED")
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    before = await counts(rig.engine)
    resp = await patch_raw(rig, won, {"status": "OUT_FOR_DELIVERY"})
    assert resp.status_code == 409 and resp.json()["code"] == "FLAG_OFF"  # plan D16: the default is OFF
    assert await counts(rig.engine) == before
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    assert (await patch(rig, won, {"status": "OUT_FOR_DELIVERY"}))["status"] == "OUT_FOR_DELIVERY"
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=False)
    # a prize that is already out may still be recorded as delivered (ledger review L4)
    assert (await patch(rig, won, {"status": "DELIVERED", "proof": PROOF}))["status"] == "DELIVERED"


async def test_admin_forfeit_with_reason(rig: ApiRig, won: Awarded) -> None:
    out = await patch(rig, won, {"status": "FORFEITED", "reason": "winner declined the prize"})
    assert out["status"] == "FORFEITED"
    assert await _status(rig, won) == ("FORFEITED", "FORFEITED", "FORFEITED")
    audit = (await claim_audit(rig.engine, won.drop_id))[-1]
    assert audit.action == "claim.forfeited" and audit.data["reason"] == "winner declined the prize"


async def test_admin_forfeit_from_unclaimed(rig: ApiRig) -> None:
    fresh = await awarded_drop(rig, losers=0, prefix="Staff")
    out = await patch(rig, fresh, {"status": "FORFEITED", "reason": "winner is on the staff list"})
    assert out["status"] == "FORFEITED" and out["contactPhone"] is None
    assert await _status(rig, fresh) == (None, "FORFEITED", "FORFEITED")
    winner = (await rig.client.get(fresh.url(), headers=fresh.winner.headers())).json()
    assert winner["status"] == "FORFEITED" and winner["contactPhone"] is None


async def test_admin_same_key_replays(rig: ApiRig, won: Awarded) -> None:
    key = uuid.uuid4()
    headers = rig.admin_headers("OPS", key=key)
    first = await rig.client.post(
        f"/v1/admin/claims/{won.drop_id}/attempts", json={"outcome": "BUSY"}, headers=headers
    )
    again = await rig.client.post(
        f"/v1/admin/claims/{won.drop_id}/attempts", json={"outcome": "BUSY"}, headers=headers
    )
    assert (first.status_code, again.status_code) == (200, 200) and first.json() == again.json()
    async with rig.engine.connect() as conn:
        n = (
            await conn.execute(
                text("SELECT count(*) FROM claim_contact_attempts WHERE drop_id = :d"), {"d": won.drop_id}
            )
        ).scalar_one()
    assert n == 1


async def test_admin_replay_reads_the_personal_fields_now(rig: ApiRig, won: Awarded) -> None:
    """The key keeps no personal data (security review H1); a replay is the stored answer, them read now."""
    key = uuid.uuid4()
    headers = rig.admin_headers("OPS", key=key)
    body = {"outcome": "BUSY"}
    first = await rig.client.post(f"/v1/admin/claims/{won.drop_id}/attempts", json=body, headers=headers)
    assert first.json()["contactPhone"] == PHONE
    assert (await claim(rig, won, OTHER)).status_code == 200  # the winner changes the number meanwhile
    again = await rig.client.post(f"/v1/admin/claims/{won.drop_id}/attempts", json=body, headers=headers)
    assert again.status_code == 200
    assert again.json() == {**first.json(), "contactPhone": OTHER}
    async with rig.engine.connect() as conn:
        stored = (
            await conn.execute(
                text("SELECT response_json FROM admin_idempotency_keys WHERE key = :k"), {"k": str(key)}
            )
        ).scalar_one()
    stored = stored if isinstance(stored, dict) else json.loads(stored)
    assert (stored["contactPhone"], stored["recipientName"]) == (None, "")


async def test_a_wrong_id_never_locks_a_live_drop(rig: ApiRig) -> None:
    """Concurrency review M1: the call desk on a LIVE drop's id answers 404 without waiting for its lock."""
    live = await live_drop(rig.engine)
    async with rig.engine.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": live})  # a bid
        started = time.monotonic()
        attempts = await rig.client.post(
            f"/v1/admin/claims/{live}/attempts", json={"outcome": "BUSY"}, headers=rig.admin_headers()
        )
        patched = await rig.client.patch(
            f"/v1/admin/claims/{live}",
            json={"status": "FORFEITED", "reason": "wrong drop id here"},
            headers=rig.admin_headers(),
        )
        assert (attempts.status_code, patched.status_code) == (404, 404)
        assert time.monotonic() - started < 1.5  # never waited for the 2 s lock timeout
        await holder.rollback()


async def test_a_clock_behind_the_round_never_moves_it_back(
    rig: ApiRig, won: Awarded, clean_db: DbUrls
) -> None:
    """Concurrency review L1: as if the DB clock stepped back after the round started."""
    await superuser_sql(
        clean_db.admin,
        "UPDATE prize_claims SET round_started_at = clock_timestamp() + interval '1 minute' "
        "WHERE drop_id = :d",
        {"d": won.drop_id},
    )
    await attempt(rig, won, "REACHED")  # stamped at the round's start, not before it
    resp = await patch_raw(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    assert resp.status_code == 200, resp.text  # the REACHED call counts in its round
    async with rig.engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT a.attempted_at, c.round_started_at FROM claim_contact_attempts a "
                    "JOIN prize_claims c ON c.drop_id = a.drop_id WHERE a.drop_id = :d"
                ),
                {"d": won.drop_id},
            )
        ).one()
    assert row.attempted_at >= row.round_started_at
