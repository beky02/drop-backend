"""PATCH /me/preferences: subset updates, strict validation, opt-in to the masked phone is audited."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text

from tests._api import ApiRig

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
