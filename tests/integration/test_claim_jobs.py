"""B10: the 14-day FORFEITED job (plan D1) and the 90-day contact purge (criterion 4's job test).

Time is moved back as the superuser (the deadline, `finished_at`); the jobs decide on the DB clock.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.modules.claims.interface import forfeit_expired, purge_contacts
from tests._api import ApiRig
from tests._claims import (
    PHONE,
    PROOF,
    SLOT,
    Awarded,
    attempt,
    awarded_drop,
    claim,
    claim_audit,
    claims_rig,
    deadline_passed,
    finished_back,
    patch,
)
from tests._db import DbUrls, set_test_flags
from tests._keys import KeySet
from tests._notify import invariants_clean

pytestmark = pytest.mark.slow


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def _row(rig: ApiRig, won: Awarded) -> tuple[str | None, str, str]:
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


# ---------------------------------------------------------------- the 14-day deadline (plan D1)
async def test_forfeit_unclaimed_after_14_days(rig: ApiRig, clean_db: DbUrls) -> None:
    won = await awarded_drop(rig, losers=0)
    assert await forfeit_expired(rig.engine) == 0  # not yet
    await deadline_passed(clean_db.admin, won.drop_id)
    assert await forfeit_expired(rig.engine) == 1
    assert await _row(rig, won) == (None, "FORFEITED", "FORFEITED")  # the 0005 guard: AWARDED → FORFEITED
    [audit] = await claim_audit(rig.engine, won.drop_id)
    assert (audit.actor_type, audit.action) == ("WORKER", "claim.forfeited")
    assert audit.data == {"from": "UNCLAIMED", "to": "FORFEITED", "reason": "claim deadline passed"}
    assert await forfeit_expired(rig.engine) == 0  # once
    view = (await rig.client.get(won.url(), headers=won.winner.headers())).json()
    assert view["status"] == "FORFEITED" and view["contactPhone"] is None
    await invariants_clean(clean_db)


async def test_forfeit_unreachable_after_14_days(rig: ApiRig, clean_db: DbUrls) -> None:
    won = await awarded_drop(rig, losers=0)
    await claim(rig, won)
    await attempt(rig, won, "WRONG_NUMBER")
    await deadline_passed(clean_db.admin, won.drop_id)
    assert await forfeit_expired(rig.engine) == 1
    assert await _row(rig, won) == ("FORFEITED", "FORFEITED", "FORFEITED")
    async with rig.engine.connect() as conn:
        finished = (
            await conn.execute(
                text("SELECT finished_at FROM prize_claims WHERE drop_id = :d"), {"d": won.drop_id}
            )
        ).scalar_one()
    assert finished is not None  # the 90-day clock starts


@pytest.mark.parametrize("state", ["details_confirmed", "calling", "callback_requested", "delivery_agreed"])
async def test_no_forfeit_while_waiting_for_us(rig: ApiRig, clean_db: DbUrls, state: str) -> None:
    won = await awarded_drop(rig, losers=0)
    await claim(rig, won)
    if state in ("calling", "delivery_agreed"):
        await attempt(rig, won, "REACHED")
    if state == "callback_requested":
        await attempt(rig, won, "WRONG_NUMBER")
        assert (await rig.client.post(won.url("/callback"), headers=won.winner.headers())).status_code == 200
    if state == "delivery_agreed":
        await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    await deadline_passed(clean_db.admin, won.drop_id)
    assert await forfeit_expired(rig.engine) == 0  # left to OPS: overdue in the queue
    rows = (await rig.client.get("/v1/admin/claims", headers=rig.admin_headers("OPS"))).json()
    assert [r["overdue"] for r in rows] == [True]


async def test_unreachable_after_the_deadline_is_then_forfeited(rig: ApiRig, clean_db: DbUrls) -> None:
    won = await awarded_drop(rig, losers=0)
    await claim(rig, won)
    await attempt(rig, won, "BUSY")
    await deadline_passed(clean_db.admin, won.drop_id)
    assert await forfeit_expired(rig.engine) == 0
    await attempt(rig, won, "WRONG_NUMBER")  # the call desk keeps trying after the deadline
    assert await forfeit_expired(rig.engine) == 1


# ---------------------------------------------------------------- the 90-day purge (criterion 4)
async def _delivered(rig: ApiRig, clean_db: DbUrls, prefix: str) -> Awarded:
    won = await awarded_drop(rig, losers=0, prefix=prefix)
    await claim(rig, won)
    await attempt(rig, won, "REACHED")
    await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    await patch(rig, won, {"status": "OUT_FOR_DELIVERY"})
    await patch(rig, won, {"status": "DELIVERED", "proof": PROOF})
    return won


async def _claim_row(rig: ApiRig, won: Awarded) -> object:
    async with rig.engine.connect() as conn:
        return (
            await conn.execute(text("SELECT * FROM prize_claims WHERE drop_id = :d"), {"d": won.drop_id})
        ).one()


async def test_purge_90_days_after_delivery(rig: ApiRig, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    old = await _delivered(rig, clean_db, "Old")
    recent = await _delivered(rig, clean_db, "Recent")
    await finished_back(clean_db.admin, old.drop_id, timedelta(days=91))
    await finished_back(clean_db.admin, recent.drop_id, timedelta(days=89))
    assert await purge_contacts(rig.engine) == 1
    gone = await _claim_row(rig, old)
    kept = await _claim_row(rig, recent)
    assert gone.contact_phone is None and gone.contact_purged_at is not None  # type: ignore[attr-defined]
    assert gone.agreed_slot == {"at": SLOT["at"], "place": None}  # type: ignore[attr-defined]
    assert gone.proof["idChecked"] is True and gone.recipient_name  # type: ignore[attr-defined]  # evidence kept
    assert kept.contact_phone == PHONE and kept.agreed_slot == SLOT  # type: ignore[attr-defined]
    audit = await claim_audit(rig.engine, old.drop_id)
    assert (audit[-1].actor_type, audit[-1].action, audit[-1].data) == (
        "WORKER",
        "claim.contact_purged",
        {"after": "90 days"},
    )
    assert PHONE not in str([a.data for a in audit])
    await invariants_clean(clean_db)


async def test_purge_90_days_after_forfeit(rig: ApiRig, clean_db: DbUrls) -> None:
    won = await awarded_drop(rig, losers=0)
    await claim(rig, won)
    await patch(rig, won, {"status": "FORFEITED", "reason": "winner declined the prize"})
    assert await purge_contacts(rig.engine) == 0
    await finished_back(clean_db.admin, won.drop_id, timedelta(days=90, minutes=1))
    assert await purge_contacts(rig.engine) == 1
    assert (await _claim_row(rig, won)).contact_phone is None  # type: ignore[attr-defined]


async def test_purge_is_idempotent(rig: ApiRig, clean_db: DbUrls) -> None:
    await set_test_flags(clean_db, PRIZE_FULFILLMENT_ENABLED=True)
    won = await _delivered(rig, clean_db, "Twice")
    await finished_back(clean_db.admin, won.drop_id, timedelta(days=100))
    assert await purge_contacts(rig.engine) == 1
    assert await purge_contacts(rig.engine) == 0
    actions = [a.action for a in await claim_audit(rig.engine, won.drop_id)]
    assert actions.count("claim.contact_purged") == 1


async def test_purged_claim_reads_null(rig: ApiRig, clean_db: DbUrls) -> None:
    won = await awarded_drop(rig, losers=0)
    await claim(rig, won)
    await patch(rig, won, {"status": "FORFEITED", "reason": "winner declined the prize"})
    await finished_back(clean_db.admin, won.drop_id, timedelta(days=95))
    await purge_contacts(rig.engine)
    view = (await rig.client.get(won.url(), headers=won.winner.headers())).json()
    assert view["contactPhone"] is None and view["status"] == "FORFEITED"


async def test_replay_after_the_purge_has_no_phone(rig: ApiRig, clean_db: DbUrls) -> None:
    """Security review H2: the key kept no phone, and a replay reads it now: deleted."""
    won = await awarded_drop(rig, losers=0)
    key = uuid.uuid4()
    first = await claim(rig, won, key=key)
    assert first.json()["contactPhone"] == PHONE
    await patch(rig, won, {"status": "FORFEITED", "reason": "winner declined the prize"})
    await finished_back(clean_db.admin, won.drop_id, timedelta(days=91))
    assert await purge_contacts(rig.engine) == 1
    again = await claim(rig, won, key=key)
    assert again.status_code == 200 and again.json()["contactPhone"] is None
    async with rig.engine.connect() as conn:
        kept = [
            r[0] if isinstance(r[0], str) else json.dumps(r[0])
            for r in await conn.execute(text("SELECT response_json FROM idempotency_keys"))
        ]
    assert kept and not any(PHONE in body for body in kept)


async def test_a_busy_claim_doesnt_stop_the_forfeit_run(
    rig: ApiRig, clean_db: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ledger review L5: one lock timeout skips that drop for this minute; the others are forfeited."""
    import app.modules.claims.service as claims_service

    busy = await awarded_drop(rig, losers=0, prefix="Busy")
    free = await awarded_drop(rig, losers=0, prefix="Free")
    for won in (busy, free):
        await deadline_passed(clean_db.admin, won.drop_id)
    monkeypatch.setattr(claims_service, "LIFECYCLE_LOCK_TIMEOUT_MS", 200)
    async with rig.engine.connect() as holder:
        await holder.begin()
        await holder.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE"), {"d": busy.drop_id})
        assert await forfeit_expired(rig.engine) == 1
        await holder.rollback()
    assert (await _row(rig, free))[1] == "FORFEITED" and (await _row(rig, busy))[1] == "UNCLAIMED"
    assert await forfeit_expired(rig.engine) == 1  # the next run gets it
