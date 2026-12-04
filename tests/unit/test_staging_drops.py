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
from tools.staging_drops import (
    StagingError,
    admin_url,
    create_and_publish,
    drop_body,
    list_drops,
    product_row,
)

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
    drops._check_schedule(
        spec.registration_opens_at, spec.start_at, NOW, "startAt", lead_ms=MIN_START_LEAD_MS
    )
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


@pytest.mark.parametrize("start_in", [-5, 0, 1, 2])
def test_a_start_too_soon_is_refused_here(start_in: int) -> None:
    with pytest.raises(StagingError, match=r"at least 3 minutes \(the server's start lead is the floor"):
        drop_body(PRODUCT, start_in_min=start_in, now=NOW)


def test_the_shortest_start_passes_stagings_lead() -> None:
    """B25e: staging's lead is 1 minute (render.yaml's `drop-staging-admin` `MIN_START_LEAD_S`, held by
    `tests/unit/test_render_blueprint.py`); the tool asks the lead plus its 90 s HTTP timeout (a sleeping
    admin service takes about a minute to wake before the create), so the publish still has the lead, and its
    shortest start passes the guardrails."""
    staging_lead_ms = 60_000
    # concurrency-clock MINOR 2: the publish still has the lead left after a cold service's full timeout
    assert staging_lead_ms + staging_drops.HTTP_TIMEOUT_S * 1000 <= staging_drops.MIN_START_IN * 60_000
    body = drop_body(PRODUCT, start_in_min=staging_drops.MIN_START_IN, now=NOW)
    spec = AdminDropCreateIn.model_validate(body).spec()
    drops._check_schedule(spec.registration_opens_at, spec.start_at, NOW, "startAt", lead_ms=staging_lead_ms)


def test_the_default_start_is_six_minutes(monkeypatch: pytest.MonkeyPatch) -> None:
    """B25e: the owner's ~5-minute test drop without a flag; a server still at 15 minutes answers 422, which
    the tool prints as it is."""
    seen: dict[str, Any] = {}

    def fake_drop(args: Any, environ: Any) -> None:
        seen["start_in"] = args.start_in

    monkeypatch.setattr(staging_drops, "_drop", fake_drop)
    monkeypatch.setenv("DROP_ENV", "staging")
    assert staging_drops.main(["drop", "--product", str(PRODUCT)]) == 0
    assert seen["start_in"] == staging_drops.DEFAULT_START_IN == 6
    body = drop_body(PRODUCT, start_in_min=staging_drops.DEFAULT_START_IN, now=NOW)
    assert body["startAt"] == "2026-12-02T09:06:00.000Z"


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


@pytest.mark.parametrize(
    ("raw", "origin"),
    [
        ("https://drop-staging-admin.onrender.com", "https://drop-staging-admin.onrender.com"),
        ("https://drop-staging-admin-x1y2.onrender.com/", "https://drop-staging-admin-x1y2.onrender.com"),
        ("  https://admin.example:8443 ", "https://admin.example:8443"),
        ("http://127.0.0.1:8002", "http://127.0.0.1:8002"),  # dev and tests only
        ("http://localhost:8002", "http://localhost:8002"),
        ("http://[::1]:8002", "http://[::1]:8002"),
        ("HTTPS://Drop-Staging-Admin-AB12.onrender.com", "https://drop-staging-admin-ab12.onrender.com"),
    ],
)
def test_the_admin_url_is_an_https_origin(raw: str, origin: str) -> None:
    """B28a (plan D2): the admin API is the drop-staging-admin web service, not the worker's loopback."""
    assert admin_url({"ADMIN_API_URL": raw}) == origin


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "drop-staging-admin.onrender.com",
        "http://drop-staging-admin.onrender.com",  # the token in the clear
        "https://drop-staging-admin.onrender.com/v1/admin",
        "https://drop-staging-admin.onrender.com?x=1",
        "https://drop-staging-admin.onrender.com#x",
        "https://user:secret-pw@drop-staging-admin.onrender.com",
        "https://evil.example@drop-staging-admin.onrender.com",
        "https://drop-staging-admin.onrender.com:99999",
        "ftp://drop-staging-admin.onrender.com",
        "https://",
        "https://evil.example\\.a.onrender.com",  # security-privacy n2: not host names
        "https://a.example;x",
        "https://a.example:",
        "https://a.example:0",
        "https://-a.example",
        "https://a_b.example",
        "http://[::2]:8002",
        "https://a.example\n.evil.example",  # security re-review: urlsplit would join these into one host
        "https://a.example\t.evil.example",
        "https://a.example .evil.example",
    ],
)
def test_the_admin_url_is_refused_without_echoing_it(raw: str) -> None:
    with pytest.raises(StagingError, match="ADMIN_API_URL") as caught:
        admin_url({"ADMIN_API_URL": raw})
    assert "secret-pw" not in str(caught.value) and "evil.example" not in str(caught.value)
    assert "Render page" in str(caught.value) and "onrender.com" not in str(caught.value)  # no default host


def test_drop_and_list_need_the_admin_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With a token but no ADMIN_API_URL, `drop` and `list` say what to set, before any request."""
    monkeypatch.setenv("DROP_ENV", "staging")
    monkeypatch.setenv("TOKEN", TOKEN)
    monkeypatch.delenv("ADMIN_API_URL", raising=False)
    for argv in (["list"], ["drop", "--product", str(PRODUCT)]):
        assert staging_drops.main(argv) == 1
        err = capsys.readouterr().err
        assert "export ADMIN_API_URL=https://" in err and TOKEN not in err
