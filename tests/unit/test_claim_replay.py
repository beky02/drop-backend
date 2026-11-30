"""B23d: a replayed `Claim` (`claims.service.stored_json` → `with_personal`). The stored copy holds no name,
phone or place; a replay reads them now. A body stored before B23d lacks `Claim`'s three later fields: they
are filled from the claim as it is now (contract-keeper MINOR 2), so a replay is always a whole `Claim`. B23c
(0.13.30): `showDeliveryPhoto` is always read now."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from app.modules.claims.interface import ClaimView, claim_json, stored_json, with_personal

CONFIRMED = datetime(2026, 12, 1, 9, 0, 0, 123000, tzinfo=UTC)
DEADLINE = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)


def _view(**changes: object) -> ClaimView:
    fields: dict[str, object] = {
        "drop_id": uuid.UUID("0190c5a0-0000-7000-8000-0000000000d1"),
        "status": "CALLING",
        "recipient_name": "ሰላም ገብሬ",
        "name_editable": True,
        "details_editable": True,
        "confirmed_at": CONFIRMED,
        "show_delivery_photo": False,
        "contact_phone": "+251911223344",
        "attempts": 1,
        "last_attempt_at": None,
        "agreed_slot": {"at": "2026-12-02T10:00:00.000Z", "place": "Bole"},
        "delivered_at": None,
        "claim_deadline": DEADLINE,
    }
    fields.update(changes)
    return ClaimView(**fields)  # type: ignore[arg-type]


def test_the_stored_copy_holds_no_personal_data() -> None:
    stored = stored_json(claim_json(_view(), "+251 11 000 0000"))
    personal = (stored["recipientName"], stored["contactPhone"], stored["agreedSlot"]["place"])
    assert personal == (None, None, None)
    assert "ሰላም" not in json.dumps(stored, ensure_ascii=False)


def test_a_replay_reads_the_personal_fields_now() -> None:
    stored = stored_json(claim_json(_view(), "+251 11 000 0000"))
    now = _view(recipient_name="Selam G.", contact_phone="+251722334455", name_editable=False)
    again = with_personal(json.dumps(stored), now)
    assert (again["recipientName"], again["contactPhone"], again["agreedSlot"]["place"]) == (
        "Selam G.",
        "+251722334455",
        "Bole",
    )
    assert again["nameEditable"] is True  # the stored answer's flags (rule 5), not the claim's now


def test_a_body_stored_before_b23d_gets_the_three_fields() -> None:
    old = stored_json(claim_json(_view(), "+251 11 000 0000"))
    for name in ("nameEditable", "detailsEditable", "confirmedAt"):
        del old[name]
    again = with_personal(old, _view(name_editable=False, details_editable=True))
    assert (again["nameEditable"], again["detailsEditable"]) == (False, True)
    assert again["confirmedAt"] == "2026-12-01T09:00:00.123Z"
    unclaimed = with_personal(dict(old), _view(status="UNCLAIMED", confirmed_at=None))
    assert unclaimed["confirmedAt"] is None


def test_a_replay_reads_show_delivery_photo_now() -> None:
    """B23c (security review M4): `showDeliveryPhoto` is read now on every replay, also of a `Claim` stored
    before 0.13.30 (none then): a retried withdrawal never reports "hidden" while a later one showed it."""
    old = stored_json(claim_json(_view(), "+251 11 000 0000"))
    del old["showDeliveryPhoto"]
    assert with_personal(old, _view(show_delivery_photo=True))["showDeliveryPhoto"] is True
    hidden = stored_json(claim_json(_view(show_delivery_photo=False), "+251 11 000 0000"))
    assert with_personal(hidden, _view(show_delivery_photo=True))["showDeliveryPhoto"] is True
    assert with_personal(hidden, _view(show_delivery_photo=False))["showDeliveryPhoto"] is False
