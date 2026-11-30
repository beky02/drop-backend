"""B16c: an account made by phone has no telebirr open id, so a PUSH notice to it is skipped `NO_CHANNEL`
instead of being sent to the text "None" (`users.notification_contacts` used `str(None)`)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.modules.notifications.service import _skip_reason
from app.modules.users.interface import NotifyContact, Preferences

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


def _contact(open_id: str | None) -> NotifyContact:
    return NotifyContact(
        user_id=uuid.uuid4(),
        msisdn="+251912000901",
        open_id=open_id,
        locale="en",
        active=True,
        consented=True,
        preferences=Preferences("en", False, True, True, False, False),
    )


def _row(channel: str) -> SimpleNamespace:
    return SimpleNamespace(
        kind="RESULT_WON",
        marketing=False,
        channel=channel,
        drop_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        params={},
    )


def test_push_without_open_id_is_skipped() -> None:
    assert _skip_reason(_row("PUSH"), _contact(None), {}, True, set(), NOW) == "NO_CHANNEL"


@pytest.mark.parametrize(("channel", "open_id"), [("PUSH", "open-1"), ("SMS", None), ("SMS", "open-1")])
def test_other_notices_still_go(channel: str, open_id: str | None) -> None:
    assert _skip_reason(_row(channel), _contact(open_id), {}, True, set(), NOW) is None
