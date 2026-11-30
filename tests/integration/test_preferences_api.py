"""PATCH /me/preferences: subset updates, strict validation, opt-in to the masked phone is audited; B22d:
a patch that only turns notices or the mask off needs no consent, any other still does (plan D5); B22e:
`homeChecklistHidden` round-trips and needs the consent, and an account not made by sign-up starts with
`smsReminders` on (plan criteria 3, 4a)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from tests._api import ApiRig
from tests.contract.test_b04_responses_match_contract import check

pytestmark = pytest.mark.slow


async def _patch(api: ApiRig, session: dict[str, Any], body: dict[str, Any]) -> Any:
    return await api.client.patch("/v1/me/preferences", json=body, headers=api.write_headers(session))


async def test_patch_subset_returns_full_preferences(api: ApiRig) -> None:
    session = await api.consented_session()
    resp = await _patch(api, session, {"locale": "en", "smsReminders": True})
    assert resp.status_code == 200
    assert resp.json() == {
        "locale": "en",
        "showMaskedPhone": False,
        "remindersEnabled": True,
        "smsReminders": True,
        "newDropAlerts": False,
        "homeChecklistHidden": False,
    }
    assert (await api.me(session))["preferences"] == resp.json()


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"locale": "fr"},
        {"locale": None},
        {"showMaskedPhone": "yes"},
        {"showMaskedPhone": 1},
        {"theme": "dark"},
    ],
)
async def test_invalid_preferences_422(api: ApiRig, body: dict[str, Any]) -> None:
    session = await api.consented_session()
    resp = await _patch(api, session, body)
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")


async def test_show_masked_phone_changes_are_audited_locale_is_not(api: ApiRig) -> None:
    session = await api.consented_session()
    await _patch(api, session, {"locale": "en"})
    await _patch(api, session, {"showMaskedPhone": True})
    await _patch(api, session, {"showMaskedPhone": True})  # no change → no row
    await _patch(api, session, {"showMaskedPhone": False})
    async with api.engine.connect() as conn:
        rows = (
            (
                await conn.execute(
                    text(
                        "SELECT data FROM audit_log "
                        "WHERE action = 'user.show_masked_phone_changed' ORDER BY id"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert [r["showMaskedPhone"] for r in rows] == [True, False]


# ---------------------------------------------------------------- B22d: the consent-free opt-out (plan D5)
SWITCHES = ["showMaskedPhone", "remindersEnabled", "smsReminders", "newDropAlerts"]


async def _stale_session(api: ApiRig, *, never: bool) -> dict[str, Any]:
    """A session without the current consent: never accepted (`never`), or an older version than today's.
    Every switch on first (while consented), so turning them off changes something."""
    session = await api.consented_session()
    assert (await _patch(api, session, dict.fromkeys(SWITCHES, True))).status_code == 200
    async with api.engine.begin() as conn:
        version = None if never else "2025-01-01"
        await conn.execute(text("UPDATE users SET consent_version = :v"), {"v": version})
    assert (await api.me(session))["consentRequired"] is True
    return session


async def _written(api: ApiRig) -> tuple[int, int]:
    """(idempotency rows, audit rows of the mask's switch) so far."""
    async with api.engine.connect() as conn:
        keys = (await conn.execute(text("SELECT count(*) FROM idempotency_keys"))).scalar_one()
        audits = (
            await conn.execute(
                text("SELECT count(*) FROM audit_log WHERE action = 'user.show_masked_phone_changed'")
            )
        ).scalar_one()
    return int(keys), int(audits)


@pytest.mark.parametrize("never", [True, False], ids=["never-consented", "old-version"])
@pytest.mark.parametrize(
    "body",
    [*({name: False} for name in SWITCHES), dict.fromkeys(SWITCHES, False)],
    ids=[*SWITCHES, "all-four"],
)
async def test_off_only_patch_needs_no_consent(api: ApiRig, body: dict[str, Any], never: bool) -> None:
    session = await _stale_session(api, never=never)
    keys, audits = await _written(api)
    key = uuid.uuid4()
    resp = await api.client.patch("/v1/me/preferences", json=body, headers=api.write_headers(session, key))
    assert resp.status_code == 200, resp.text
    assert {name: resp.json()[name] for name in SWITCHES} == {name: name not in body for name in SWITCHES}
    assert (await api.me(session))["preferences"] == resp.json()
    masked = "showMaskedPhone" in body
    assert await _written(api) == (
        keys + 1,
        audits + masked,
    )  # stored under the key; the mask's change audited
    replay = await api.client.patch("/v1/me/preferences", json=body, headers=api.write_headers(session, key))
    assert (replay.status_code, replay.json()) == (200, resp.json())
    again = await _patch(api, session, body)  # turning off what is already off passes too, nothing audited
    assert again.status_code == 200 and await _written(api) == (keys + 2, audits + masked)


@pytest.mark.parametrize(
    "body",
    [
        {"locale": "en"},
        *({name: True} for name in SWITCHES),
        {"showMaskedPhone": False, "locale": "am"},  # a withdrawal with something else
        {"smsReminders": False, "newDropAlerts": True},
        {"homeChecklistHidden": True},  # B22e: not an opt-out, either way
        {"homeChecklistHidden": False},
        {"smsReminders": False, "homeChecklistHidden": False},
    ],
)
async def test_other_patches_still_need_consent(api: ApiRig, body: dict[str, Any]) -> None:
    session = await _stale_session(api, never=False)
    before = (await api.me(session))["preferences"]
    written = await _written(api)
    resp = await _patch(api, session, body)
    assert (resp.status_code, resp.json()["code"]) == (403, "CONSENT_REQUIRED")
    assert resp.headers["content-type"] == "application/problem+json"
    assert (await api.me(session))["preferences"] == before  # nothing written
    assert await _written(api) == written  # no key stored, no audit row


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"showMaskedPhone": "false"},
        {"showMaskedPhone": 0},
        {"smsReminders": None},
        {"theme": "dark"},
        {"homeChecklistHidden": None},
        {"homeChecklistHidden": "true"},
        {"homeChecklistHidden": 1},
        {"home_checklist_hidden": True},
    ],
)
async def test_bad_body_is_422_before_the_consent_check(api: ApiRig, body: dict[str, Any]) -> None:
    """The body is parsed first (the route's order, the contract): 422 with or without the consent."""
    session = await _stale_session(api, never=True)
    written = await _written(api)
    resp = await _patch(api, session, body)
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")
    assert await _written(api) == written


async def test_off_only_patch_needs_a_session(api: ApiRig) -> None:
    resp = await api.client.patch(
        "/v1/me/preferences", json={"smsReminders": False}, headers={"Idempotency-Key": str(uuid.uuid4())}
    )
    assert (resp.status_code, resp.json()["code"]) == (401, "UNAUTHENTICATED")


# ---------------------------------------------------------------- B22e: Home's checklist, the SMS default
async def test_home_checklist_hidden_round_trips(api: ApiRig, contract: dict[str, Any]) -> None:
    """Criterion 3: false for a new account; closed and shown again through the patch; `GET /me` shows it in
    `preferences` and `onboarding`. A replay returns its stored answer and changes nothing; nothing is audited
    (only the mask is)."""
    session = await api.consented_session()
    me = await api.me(session)
    assert (me["preferences"]["homeChecklistHidden"], me["onboarding"]["checklistHidden"]) == (False, False)
    keys, audits = await _written(api)
    first = uuid.uuid4()
    answers = []
    for hidden, key in ((True, first), (False, None)):
        resp = await api.client.patch(
            "/v1/me/preferences",
            json={"homeChecklistHidden": hidden},
            headers=api.write_headers(session, key),
        )
        check(contract, "PATCH", "/me/preferences", resp)
        assert resp.status_code == 200 and resp.json()["homeChecklistHidden"] is hidden, resp.text
        got = await api.client.get("/v1/me", headers=api.bearer(session))
        check(contract, "GET", "/me", got)
        assert got.json()["preferences"] == resp.json()
        assert got.json()["onboarding"]["checklistHidden"] is hidden
        answers.append(resp.json())
    replay = await api.client.patch(
        "/v1/me/preferences", json={"homeChecklistHidden": True}, headers=api.write_headers(session, first)
    )
    assert (replay.status_code, replay.json()) == (200, answers[0])
    assert (await api.me(session))["preferences"]["homeChecklistHidden"] is False  # the replay wrote nothing
    assert await _written(api) == (keys + 2, audits)


async def test_home_checklist_hidden_needs_consent(api: ApiRig) -> None:
    """Criterion 3: not an opt-out (B22d's `OPT_OUTS`): 403 without the current consent, either way; nothing
    written."""
    session = await _stale_session(api, never=False)
    written = await _written(api)
    for hidden in (True, False):
        resp = await _patch(api, session, {"homeChecklistHidden": hidden})
        assert (resp.status_code, resp.json()["code"]) == (403, "CONSENT_REQUIRED")
    assert (await api.me(session))["preferences"]["homeChecklistHidden"] is False
    assert await _written(api) == written


async def test_a_telebirr_account_starts_with_sms_reminders_on(api: ApiRig, contract: dict[str, Any]) -> None:
    """Criterion 4a (O14, 0021's default): an account made by the telebirr login (`insert_user`) starts with
    SMS on; the other switches keep their defaults. Sign-up's switch decides for a phone account
    (`test_signup_api.py`)."""
    session = await api.login()
    resp = await api.client.get("/v1/me", headers=api.bearer(session))
    check(contract, "GET", "/me", resp)
    assert resp.json()["preferences"] == {
        "locale": "en",
        "showMaskedPhone": False,
        "remindersEnabled": True,
        "smsReminders": True,
        "newDropAlerts": False,
        "homeChecklistHidden": False,
    }
