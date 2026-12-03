"""`tools/staging_drops.py`: the staging product and drop helper (no database; the product insert and a draft
made from it are in `tests/integration/test_render_predeploy.py`)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.schedule import MIN_START_LEAD_MS, PHASE_KINDS, validate_phase_kinds
from app.modules.admin.schemas import AdminDropCreateIn
from app.modules.drops import service as drops
from tools import staging_drops
from tools.staging_drops import StagingError, create_and_publish, drop_body, list_drops, product_row

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
PRODUCT = uuid.UUID("0190a5d0-0000-7000-8000-0000000000a1")
TOKEN = "header.payload.signature"


def test_the_drop_body_passes_the_apis_model_and_guardrails() -> None:
    body = drop_body(PRODUCT, start_in_min=40, now=NOW)
    model = AdminDropCreateIn.model_validate(body)
    spec = model.spec()
    drops._check_ladder(spec.ladder_santim, spec.entry_fee_santim)
    drops._check_phases(spec.phases, "phases")
    assert validate_phase_kinds(spec.kinds) == ("OK", None)
    drops._check_schedule(spec.registration_opens_at, spec.start_at, NOW, "startAt")
    assert (
        body["startAt"] == "2026-12-02T09:40:00.000Z"
        and body["registrationOpensAt"] == "2026-12-02T09:00:00.000Z"
    )
    # B26c (0.13.36): every phase with its kind; admin create refuses maxDurationS and minRegistrations
    assert [phase["kind"] for phase in body["phases"]] == list(PHASE_KINDS)
    assert "maxDurationS" not in body and "minRegistrations" not in body


def test_no_min_registrations_flag() -> None:
    """B26c (B25c folded): `--min-registrations` went with the field admin create refuses."""
    with pytest.raises(SystemExit) as caught:
        staging_drops.main(["drop", "--product", str(PRODUCT), "--min-registrations", "2"])
    assert caught.value.code == 2  # argparse: an unknown argument


@pytest.mark.parametrize("start_in", [0, 14, 19])
def test_a_start_too_soon_is_refused_here(start_in: int) -> None:
    with pytest.raises(StagingError, match="at least 20"):
        drop_body(PRODUCT, start_in_min=start_in, now=NOW)


def test_the_shortest_start_passes_the_servers_lead() -> None:
    """B25a: the server wants 15 minutes (`core.schedule.MIN_START_LEAD_MS`); the tool asks 5 more for the
    request and the publish, and its shortest start passes the guardrails."""
    assert staging_drops.MIN_START_IN * 60_000 >= MIN_START_LEAD_MS + 5 * 60_000
    body = drop_body(PRODUCT, start_in_min=staging_drops.MIN_START_IN, now=NOW)
    spec = AdminDropCreateIn.model_validate(body).spec()
    drops._check_schedule(spec.registration_opens_at, spec.start_at, NOW, "startAt")


def test_the_product_row_is_integer_santim_and_https() -> None:
    row = product_row(
        name="Galaxy A17", cost_etb=33_000, image="https://x.example/a.webp", category="PHONE",
        condition="NEW", product_id=PRODUCT,
    )  # fmt: skip
    assert row["cost_santim"] == 3_300_000 and isinstance(row["cost_santim"], int)
    for bad in (
        {"image": "http://x.example/a.webp"},
        {"image": "https://x.example/a b.webp"},
        {"cost_etb": 0},
        {"name": " padded "},
        {"category": "CAR"},
    ):
        kwargs: dict[str, Any] = {
            "name": "Galaxy A17", "cost_etb": 1, "image": "https://x.example/a.webp", "category": "PHONE",
            "condition": "NEW", "product_id": PRODUCT, **bad,
        }  # fmt: skip
        with pytest.raises(StagingError):
            product_row(**kwargs)


class _Response:
    def __init__(self, status: int, body: Any) -> None:
        self.status_code, self._body, self.text = status, body, str(body)

    def json(self) -> Any:
        return self._body


class _Client:
    """Records the admin API calls; answers as the API does."""

    def __init__(self, publish_status: int = 200) -> None:
        self.calls: list[tuple[str, str, dict[str, str], Any]] = []
        self.publish_status = publish_status

    def post(self, path: str, *, json: Any, headers: dict[str, str]) -> _Response:
        self.calls.append(("POST", path, headers, json))
        if path == "/v1/admin/drops":
            return _Response(201, {"id": "d-1", "code": "ABC123"})
        if self.publish_status != 200:
            return _Response(self.publish_status, {"code": "INVALID_STATE", "detail": "too late"})
        return _Response(200, {"id": "d-1", "status": "SCHEDULED"})

    def get(self, path: str, *, headers: dict[str, str]) -> _Response:
        self.calls.append(("GET", path, headers, None))
        return _Response(200, [{"id": "d-1", "status": "SCHEDULED"}])


def test_create_then_publish_with_fresh_keys() -> None:
    client = _Client()
    drop = create_and_publish(client, TOKEN, {"productId": str(PRODUCT)})
    assert drop["code"] == "ABC123"
    (create, publish) = client.calls
    assert (create[1], publish[1]) == ("/v1/admin/drops", "/v1/admin/drops/d-1/publish")
    assert create[2]["Authorization"] == publish[2]["Authorization"] == f"Bearer {TOKEN}"
    assert create[2]["Idempotency-Key"] != publish[2]["Idempotency-Key"]
    assert publish[3] == {"reason": "staging test drop"}
    assert list_drops(client, TOKEN) == [{"id": "d-1", "status": "SCHEDULED"}]


def test_a_refusal_names_the_problem_never_the_token() -> None:
    with pytest.raises(StagingError, match="publish answered 409 \\(INVALID_STATE") as caught:
        create_and_publish(_Client(publish_status=409), TOKEN, {})
    assert TOKEN not in str(caught.value)


def test_refuses_outside_staging_and_without_a_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DROP_ENV", "dev")
    assert staging_drops.main(["list"]) == 1
    assert "staging only" in capsys.readouterr().err
    monkeypatch.setenv("DROP_ENV", "staging")
    monkeypatch.delenv("TOKEN", raising=False)
    assert staging_drops.main(["drop", "--product", str(PRODUCT)]) == 1
    assert "read -rs TOKEN" in capsys.readouterr().err
