"""B34a: `AdminPollCreateIn` (plan D7) without a database, the `AdminPoll` JSON (status by the database
clock), and the Postman collection's poll requests (D12)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.modules.admin.schemas import AdminPollCreateIn, admin_poll_out
from app.modules.polls.interface import OptionTotal, Poll

T0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def _body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "title": "December's prize",
        "opensAt": "2026-12-05T12:00:00.000Z",
        "endsAt": "2026-12-12T12:00:00.000Z",
        "options": [{"label": "Galaxy A17"}, {"label": "Smart TV"}],
    }
    body.update(overrides)
    return body


def test_a_valid_body_and_its_spec() -> None:
    spec = AdminPollCreateIn.model_validate(_body(opensAt="2026-12-05T15:00:00.123999+03:00")).spec()
    assert spec.opens_at == datetime(2026, 12, 5, 12, 0, 0, 123000, tzinfo=UTC)  # UTC, floored to the ms
    assert spec.labels == ("Galaxy A17", "Smart TV")


@pytest.mark.parametrize(
    "overrides",
    [
        {"endsAt": "2026-12-05T12:00:00.000Z"},  # = opensAt
        {"endsAt": "2026-12-05T11:59:59.999Z"},
        {"endsAt": "2027-03-05T12:00:00.001Z"},  # 90 days and 1 ms
        {"options": [{"label": "A"}, {"label": "a"}]},
        {"options": [{"label": "Straße"}, {"label": "STRASSE"}]},  # casefolded
        {"options": [{"label": "Galaxy A17"}, {"label": "Galaxy  A17"}]},  # security review n2: look-alikes
        {"options": [{"label": "Galaxy A17"}, {"label": "Galaxy\u00a0A17"}]},
        {"options": [{"label": "Galaxy"}, {"label": "\uff27alaxy"}]},
        {"options": [{"label": "A"}] * 1},
        {"options": [{"label": str(n)} for n in range(7)]},
        {"title": "see t.me/drop"},
        {"opensAt": "2026-12-05"},  # a date-time only
        {"opensAt": 1764936000000},
        {"pollId": str(uuid.uuid4())},
        {"title": "two lines"},
    ],
)
def test_bodies_refused(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AdminPollCreateIn.model_validate(_body(**overrides))


def test_ninety_days_fit() -> None:
    AdminPollCreateIn.model_validate(_body(endsAt="2027-03-05T12:00:00.000Z"))


def _poll(status: str, *, closed_at: datetime | None = None, votes: tuple[int, int] = (3, 1)) -> Poll:
    return Poll(
        id=uuid.uuid4(),
        title="A",
        status=status,  # type: ignore[arg-type]
        opens_at=T0,
        ends_at=T0 + timedelta(days=1),
        opened_at=None if status == "DRAFT" else T0,
        closed_at=closed_at,
        created_by=uuid.uuid4(),
        created_at=T0,
        options=tuple(OptionTotal(id=uuid.uuid4(), label=f"O{n}", votes=v) for n, v in enumerate(votes)),
    )


def test_admin_poll_status_by_the_clock() -> None:
    live = admin_poll_out(_poll("OPEN"), T0 + timedelta(hours=1))
    assert (live["status"], live["closedAt"], live["totalVotes"]) == ("OPEN", None, 4)
    assert [(o["votes"], o["percent"]) for o in live["options"]] == [(3, 75), (1, 25)]
    ended = admin_poll_out(_poll("OPEN"), T0 + timedelta(days=1))
    assert (ended["status"], ended["closedAt"]) == ("CLOSED", "2026-12-06T12:00:00.000Z")  # at its end
    early = admin_poll_out(_poll("CLOSED", closed_at=T0 + timedelta(hours=2)), T0 + timedelta(days=2))
    assert (early["status"], early["closedAt"]) == ("CLOSED", "2026-12-05T14:00:00.000Z")
    draft = admin_poll_out(_poll("DRAFT", votes=(0, 0)), T0 + timedelta(days=2))
    assert (draft["status"], draft["openedAt"], draft["closedAt"]) == ("DRAFT", None, None)
    assert [o["percent"] for o in draft["options"]] == [0, 0]


def test_the_postman_poll_requests() -> None:
    root = Path(__file__).resolve().parents[2]
    raw = (root / "docs" / "postman" / "drop-staging-admin.postman_collection.json").read_text()
    collection = json.loads(raw)
    items = {i["name"]: i for i in collection["item"]}
    make = items["Polls 1. Make a poll (DRAFT)"]
    body = json.loads(make["request"]["body"]["raw"])
    body.update(opensAt="2026-12-05T12:00:00.000Z", endsAt="2026-12-12T12:00:00.000Z")  # the script's
    AdminPollCreateIn.model_validate(body)
    (pre,) = [e for e in make["event"] if e["listen"] == "prerequest"]
    assert "7 * 24 * 60 * 60 * 1000" in "\n".join(pre["script"]["exec"])
    for name, path in (("Polls 2. Open the poll", "open"), ("Polls 3. Close the poll", "close")):
        request = items[name]["request"]
        assert request["method"] == "POST" and "body" not in request
        assert request["url"]["raw"] == f"{{{{baseUrl}}}}/v1/admin/polls/{{{{pollId}}}}/{path}"
        assert {h["key"] for h in request["header"]} == {"Idempotency-Key"}
    assert items["List polls (results)"]["request"]["url"]["raw"] == "{{baseUrl}}/v1/admin/polls"
    assert {v["key"] for v in collection["variable"]} >= {"pollId", "pollOpensAt", "pollEndsAt"}
