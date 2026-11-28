"""B23d (O16): the recipient name a winner whose account was made by phone types at the claim (plan §2).

- A phone account's first claim needs `recipientName` (422 NAME_REQUIRED, nothing written); a later call keeps
  it or changes it while the details are editable; from DELIVERY_AGREED on and past the deadline, 409 first.
- A KYC account never sends one (422 NAME_LOCKED).
- `nameEditable`, `detailsEditable`, `confirmedAt` in every `Claim`.
- The typed name is personal data: never audited, logged or kept with an Idempotency-Key; deleted with the
  phone.

Times are compared with values read from the database (B13a), never the wall clock.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
import structlog
from sqlalchemy import text

from app.core.hashchain import iso_ms
from app.modules.claims.interface import purge_contacts
from app.shared.logging import configure_logging, get_logger
from tests._api import ApiRig
from tests._claims import (
    OTHER,
    PHONE,
    SLOT,
    Awarded,
    as_phone_account,
    attempt,
    awarded_drop,
    callback,
    claim,
    claim_audit,
    claims_rig,
    counts,
    deadline_passed,
    finished_back,
    patch,
)
from tests._db import DbUrls
from tests._keys import KeySet

pytestmark = pytest.mark.slow

NAME = "ሰላም ገብሬ"
NEW_NAME = "Selam G. Tesfaye"


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


@pytest.fixture
async def won(rig: ApiRig) -> Awarded:
    """An award whose winner's account was made by phone (no KYC name)."""
    awarded = await awarded_drop(rig, losers=0)
    await as_phone_account(rig, awarded)
    return awarded


async def _row(rig: ApiRig, won: Awarded) -> Any:
    async with rig.engine.connect() as conn:
        return (
            await conn.execute(text("SELECT * FROM prize_claims WHERE drop_id = :d"), {"d": won.drop_id})
        ).one()


async def _view(rig: ApiRig, won: Awarded) -> dict[str, Any]:
    resp = await rig.client.get(won.url(), headers=won.winner.headers())
    assert resp.status_code == 200, resp.text
    out: dict[str, Any] = resp.json()
    return out


def _flags(body: dict[str, Any]) -> tuple[bool, bool]:
    return body["nameEditable"], body["detailsEditable"]


# ---------------------------------------------------------------- the first claim (criteria 1, 2, 6)
async def test_phone_account_needs_a_name(rig: ApiRig, won: Awarded) -> None:
    before = await _view(rig, won)
    assert (before["status"], before["recipientName"], before["confirmedAt"]) == ("UNCLAIMED", None, None)
    assert _flags(before) == (True, True)  # E1 shows the name field
    resp = await claim(rig, won)
    assert resp.status_code == 422 and resp.json()["code"] == "NAME_REQUIRED", resp.text
    assert (await counts(rig.engine, "prize_claims"))["prize_claims"] == 0
    assert await claim_audit(rig.engine, won.drop_id) == []


async def test_phone_account_claims_with_a_typed_name(rig: ApiRig, won: Awarded) -> None:
    resp = await claim(rig, won, name=NAME)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["status"], body["recipientName"], body["contactPhone"]) == ("DETAILS_CONFIRMED", NAME, PHONE)
    assert _flags(body) == (True, True)
    row = await _row(rig, won)
    assert (row.recipient_name, row.name_typed) == (NAME, True)
    assert row.confirmed_at == row.round_started_at  # the insert's DB clock
    assert body["confirmedAt"] == iso_ms(row.confirmed_at)
    assert await _view(rig, won) == body
    audit = await claim_audit(rig.engine, won.drop_id)
    assert [a.data for a in audit] == [
        {"from": "UNCLAIMED", "to": "DETAILS_CONFIRMED", "ownNumber": False, "nameTyped": True}
    ]


@pytest.mark.parametrize("name", ["Ab", "a" * 61, " Selam", "Selam 0911223344", "Selam@mail.et", None, 7])
async def test_a_name_outside_the_rule_is_422(rig: ApiRig, won: Awarded, name: object) -> None:
    resp = await rig.client.post(
        won.url("/claim"), json={"contactPhone": PHONE, "recipientName": name}, headers=won.winner.headers()
    )
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION", resp.text
    if isinstance(name, str) and len(name) >= 5:
        assert name not in resp.text  # never echoed
    assert (await counts(rig.engine, "prize_claims"))["prize_claims"] == 0


# ---------------------------------------------------------------- later calls (criteria 3, 4, 6)
async def test_the_typed_name_changes_until_delivery_agreed(rig: ApiRig, won: Awarded) -> None:
    assert (await claim(rig, won, name=NAME)).status_code == 200
    confirmed = (await _row(rig, won)).confirmed_at
    again = await claim(rig, won, name=NEW_NAME)  # DETAILS_CONFIRMED
    assert again.status_code == 200 and again.json()["recipientName"] == NEW_NAME
    calling = await attempt(rig, won, "REACHED")  # the call desk's answer carries the flags too
    assert calling["status"] == "CALLING" and _flags(calling) == (True, True)
    assert (await claim(rig, won, name=NAME)).json()["recipientName"] == NAME  # CALLING
    await attempt(rig, won, "WRONG_NUMBER")  # UNREACHABLE
    back = await claim(rig, won, OTHER, name=NEW_NAME)  # a new number and name: "call me again"
    assert back.status_code == 200, back.text
    assert (back.json()["status"], back.json()["recipientName"]) == ("CALLBACK_REQUESTED", NEW_NAME)
    assert (await claim(rig, won, OTHER, name=NAME)).json()["recipientName"] == NAME  # CALLBACK_REQUESTED
    await attempt(rig, won, "REACHED")
    agreed = await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    assert _flags(agreed) == (False, False)
    refused = await claim(rig, won, OTHER, name=NEW_NAME)
    assert refused.status_code == 409 and refused.json()["code"] == "INVALID_STATE", refused.text
    row = await _row(rig, won)
    assert (row.recipient_name, row.confirmed_at) == (NAME, confirmed)  # the first confirmation's time
    assert _flags(await _view(rig, won)) == (False, False)
    audit = await claim_audit(rig.engine, won.drop_id)
    changes = [a.data for a in audit if a.action == "claim.contact_changed"]
    assert changes[0] == {
        "from": "DETAILS_CONFIRMED",
        "to": "DETAILS_CONFIRMED",
        "phoneChanged": False,
        "nameChanged": True,
    }
    assert len(changes) == 4 and all(c["nameChanged"] for c in changes)


async def test_a_later_call_without_a_name_keeps_it(rig: ApiRig, won: Awarded) -> None:
    """Plan D1: NAME_REQUIRED is the first call's; a phone change keeps the typed name."""
    assert (await claim(rig, won, name=NAME)).status_code == 200
    resp = await claim(rig, won, OTHER)
    assert resp.status_code == 200, resp.text
    assert (resp.json()["recipientName"], resp.json()["contactPhone"]) == (NAME, OTHER)
    same = await claim(rig, won, OTHER, name=NAME)  # nothing changed: no audit row
    assert same.status_code == 200
    actions = [a.action for a in await claim_audit(rig.engine, won.drop_id)]
    assert actions == ["claim.details_confirmed", "claim.contact_changed"]


async def test_from_delivery_agreed_every_call_is_409(rig: ApiRig) -> None:
    """Checked before the name: a KYC account sending one gets 409, not NAME_LOCKED."""
    kyc = await awarded_drop(rig, losers=0, prefix="Kyc")
    assert (await claim(rig, kyc)).status_code == 200
    await attempt(rig, kyc, "REACHED")
    await patch(rig, kyc, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
    for name in (None, "Someone Else"):
        resp = await claim(rig, kyc, name=name)
        assert resp.status_code == 409 and resp.json()["code"] == "INVALID_STATE", resp.text


async def test_past_the_deadline_409_before_the_name(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    await deadline_passed(clean_db.admin, won.drop_id)
    view = await _view(rig, won)
    assert view["status"] == "UNCLAIMED" and _flags(view) == (False, False)
    resp = await claim(rig, won)  # no name: still 409, not NAME_REQUIRED
    assert resp.status_code == 409 and resp.json()["code"] == "INVALID_STATE", resp.text


async def test_a_kyc_name_is_locked_on_later_calls(rig: ApiRig) -> None:
    kyc = await awarded_drop(rig, losers=0, prefix="Kyc")
    async with rig.engine.begin() as conn:  # a KYC name the rule allows: only the lock refuses it
        await conn.execute(
            text("UPDATE users SET display_name = 'Abebe Kebede' WHERE id = :u"), {"u": kyc.winner.user_id}
        )
    first = await claim(rig, kyc)
    assert first.status_code == 200 and _flags(first.json()) == (False, True)
    assert first.json()["recipientName"] == "Abebe Kebede"
    for name in ("Abebe Kebede", "Someone Else"):  # also the same name (plan D2)
        resp = await claim(rig, kyc, OTHER, name=name)
        assert resp.status_code == 422 and resp.json()["code"] == "NAME_LOCKED", resp.text
    assert (await _view(rig, kyc))["contactPhone"] == PHONE  # nothing changed
    called = await callback(rig, kyc)
    assert called.status_code == 200 and _flags(called.json()) == (False, True)


# ---------------------------------------------------------------- privacy (criteria 7, 8, 9)
async def test_the_typed_name_is_never_audited_or_logged(
    rig: ApiRig, won: Awarded, clean_db: DbUrls, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every write the typed name goes through, the call desk's and the purge's too (security NIT 2)."""
    configure_logging("DEBUG", json=True)
    try:
        capsys.readouterr()
        get_logger("test").debug("b23d_flow_start")
        assert (await claim(rig, won)).status_code == 422  # NAME_REQUIRED
        assert (await claim(rig, won, name=NAME)).status_code == 200
        assert (await claim(rig, won, name=NEW_NAME)).status_code == 200
        await attempt(rig, won, "WRONG_NUMBER")  # UNREACHABLE: the G7 notice is queued
        assert (await callback(rig, won)).status_code == 200
        await attempt(rig, won, "REACHED")
        await patch(rig, won, {"status": "DELIVERY_AGREED", "agreedSlot": SLOT})
        await rig.client.get("/v1/admin/claims", headers=rig.admin_headers("OPS"))
        await rig.client.get(won.url(), headers=won.winner.headers())
        await patch(rig, won, {"status": "FORFEITED", "reason": "winner declined the prize"})
        await finished_back(clean_db.admin, won.drop_id, timedelta(days=91))
        assert await purge_contacts(rig.engine) == 1
        get_logger("test").info("b23d_safety_net", recipientName=NAME, recipient_name=NEW_NAME)
    finally:
        structlog.reset_defaults()
    captured = capsys.readouterr()
    async with rig.engine.connect() as conn:
        stored = [
            json.dumps(r[0]) if not isinstance(r[0], str) else r[0]
            for q in (
                "SELECT data FROM audit_log",
                "SELECT payload FROM outbox",
                "SELECT params FROM notifications",
                "SELECT response_json FROM idempotency_keys",
                "SELECT response_json FROM admin_idempotency_keys",
            )
            for r in await conn.execute(text(q))
        ]
    assert "b23d_safety_net" in captured.out  # the redaction's keys, not a missing line
    for secret in (NAME, NEW_NAME, json.dumps(NAME)[1:-1], json.dumps(NEW_NAME)[1:-1]):
        for stream in (captured.out, captured.err):
            assert secret not in stream, f"{secret!r} logged"
        for blob in stored:
            assert secret not in blob, f"{secret!r} stored in {blob}"


async def test_replay_reads_the_name_now(rig: ApiRig, won: Awarded) -> None:
    key = uuid.uuid4()
    first = await claim(rig, won, name=NAME, key=key)
    again = await claim(rig, won, name=NAME, key=key)
    assert (first.status_code, again.status_code) == (200, 200) and first.json() == again.json()
    assert (await claim(rig, won, name=NEW_NAME)).status_code == 200  # another key
    replay = await claim(rig, won, name=NAME, key=key)
    assert replay.status_code == 200 and replay.json()["recipientName"] == NEW_NAME  # read now
    assert (await _row(rig, won)).recipient_name == NEW_NAME  # the replay changed nothing


async def test_a_key_reused_with_another_name_is_422(rig: ApiRig, won: Awarded) -> None:
    key = uuid.uuid4()
    assert (await claim(rig, won, name=NAME, key=key)).status_code == 200
    other = await claim(rig, won, name=NEW_NAME, key=key)
    assert other.status_code == 422 and other.json()["code"] == "VALIDATION", other.text
    assert (await _row(rig, won)).recipient_name == NAME


async def test_purge_deletes_a_typed_name_with_the_phone(rig: ApiRig, won: Awarded, clean_db: DbUrls) -> None:
    """Plan D7: a typed name goes with the phone 90 days after the end; a KYC name stays (B10)."""
    key = uuid.uuid4()
    assert (await claim(rig, won, name=NAME, key=key)).status_code == 200
    kyc = await awarded_drop(rig, losers=0, prefix="Kyc")
    assert (await claim(rig, kyc)).status_code == 200
    for ended in (won, kyc):
        await patch(rig, ended, {"status": "FORFEITED", "reason": "winner declined the prize"})
        await finished_back(clean_db.admin, ended.drop_id, timedelta(days=91))
    assert await purge_contacts(rig.engine) == 2
    gone, kept = await _row(rig, won), await _row(rig, kyc)
    assert (gone.recipient_name, gone.contact_phone, gone.name_typed) == (None, None, True)
    assert kept.recipient_name and kept.contact_phone is None
    view = await _view(rig, won)
    assert (view["recipientName"], view["contactPhone"], view["status"]) == (None, None, "FORFEITED")
    assert view["confirmedAt"] == iso_ms(gone.confirmed_at) and _flags(view) == (False, False)
    replay = await claim(rig, won, name=NAME, key=key)
    assert replay.status_code == 200 and replay.json()["recipientName"] is None  # never "None"
