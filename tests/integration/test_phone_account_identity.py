"""B16c criterion 7: an account made by phone has no KYC name and no telebirr open id, and nothing turns
either into the text "None" (`str(None)` in `users.claim_identity` and `users.notification_contacts`).

- `claim_identity` answers `display_name` None; the winner's claim view shows `recipientName: null` (the
  contract says so), and confirming answers 422 until B23 asks for the name (never a 500, never "None").
- `notification_contacts` answers `open_id` None (a PUSH notice is then skipped: tests/unit).
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text

from app.modules.users.interface import claim_identity, notification_contacts
from tests._api import ApiRig
from tests._claims import Awarded, awarded_drop, claim, claims_rig
from tests._db import DbUrls
from tests._keys import KeySet
from tests._signup import NEW, signup, signup_body, signup_token

pytestmark = pytest.mark.slow

_BY_NUMBER = text("SELECT id FROM users WHERE msisdn = :m")


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with claims_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


async def test_claim_identity_of_phone_account_has_no_name(api: ApiRig) -> None:
    assert (await signup(api, signup_body(await signup_token(api)))).status_code == 201
    async with api.engine.connect() as conn:
        user_id = (await conn.execute(_BY_NUMBER, {"m": NEW})).scalar_one()
        who = await claim_identity(conn, user_id)
    assert who.display_name is None and who.msisdn == NEW


async def test_notification_contact_of_phone_account_has_no_open_id(api: ApiRig) -> None:
    assert (await signup(api, signup_body(await signup_token(api)))).status_code == 201
    async with api.engine.connect() as conn:
        user_id = (await conn.execute(_BY_NUMBER, {"m": NEW})).scalar_one()
        contacts = await notification_contacts(conn, [user_id], consent_version=api.settings.consent_version)
    assert contacts[user_id].open_id is None and contacts[user_id].msisdn == NEW
    assert contacts[user_id].consented is True


async def _as_phone_account(rig: ApiRig, won: Awarded) -> None:
    """The winner as an account made by phone: no KYC name, no open id."""
    async with rig.engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET display_name = NULL, telebirr_open_id = NULL WHERE id = :u"),
            {"u": won.winner.user_id},
        )


async def test_phone_winner_claim_view_has_null_name(rig: ApiRig) -> None:
    won = await awarded_drop(rig, losers=0)
    await _as_phone_account(rig, won)
    resp = await rig.client.get(won.url(), headers=won.winner.headers())
    assert resp.status_code == 200, resp.text
    assert resp.json()["recipientName"] is None and resp.json()["status"] == "UNCLAIMED"


async def test_phone_winner_confirm_needs_a_name_422(rig: ApiRig) -> None:
    won = await awarded_drop(rig, losers=0)
    await _as_phone_account(rig, won)
    resp = await claim(rig, won)
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION", resp.text
    async with rig.engine.connect() as conn:
        count = (
            await conn.execute(
                text("SELECT count(*) FROM prize_claims WHERE drop_id = :d"), {"d": won.drop_id}
            )
        ).scalar_one()
    assert count == 0  # nothing written, no "None" name
