"""B25e: the start lead is a setting (`MIN_START_LEAD_S`): 900 s (15 minutes) by default and never less in
production; dev, test and staging may go down to 60 s for test drops (the owner, 4 Dec 2026). The texts name
the lead the server uses, and the Postman collection makes a drop about 6 minutes out.

Fixed clocks only (no clock read, B13a): the API's own tests are `tests/integration/test_b25e_start_lead.py`.
"""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.schedule import MIN_START_LEAD_MS
from app.modules.drops import service as drops
from app.shared.config import Settings
from app.shared.errors import ProblemError
from tests.unit.test_client_config import _deployed
from tools import staging_drops

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
OPENS = NOW - timedelta(hours=1)
MINUTE_MS = 60_000
ROOT = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------ criterion 2: the setting and its guard
def test_the_default_is_15_minutes() -> None:
    settings = Settings(_env_file=None, drop_env="test")
    assert settings.min_start_lead_s == 900 and settings.min_start_lead_ms == MIN_START_LEAD_MS


def test_production_refuses_a_lead_under_15_minutes(monkeypatch: pytest.MonkeyPatch) -> None:
    """At start-up, like the other production guards: players get 15 minutes' notice of a drop's start."""
    _deployed(monkeypatch, "production")
    assert Settings(_env_file=None).min_start_lead_s == 900  # unset: today's 15 minutes
    for ok in ("900", "1800"):
        monkeypatch.setenv("MIN_START_LEAD_S", ok)
        assert Settings(_env_file=None).min_start_lead_ms == int(ok) * 1000
    for short in ("899", "300", "60"):
        monkeypatch.setenv("MIN_START_LEAD_S", short)
        with pytest.raises(ValidationError, match="MIN_START_LEAD_S must be at least 900 in production"):
            Settings(_env_file=None)


def test_staging_takes_one_minute(monkeypatch: pytest.MonkeyPatch) -> None:
    _deployed(monkeypatch, "staging")
    monkeypatch.setenv("MIN_START_LEAD_S", "60")
    assert Settings(_env_file=None).min_start_lead_ms == MINUTE_MS
    monkeypatch.setenv("MIN_START_LEAD_S", "59")
    with pytest.raises(ValidationError, match="min_start_lead_s"):
        Settings(_env_file=None)


@pytest.mark.parametrize("env", ["dev", "test"])
def test_dev_and_test_take_one_minute(env: str) -> None:
    assert Settings(_env_file=None, drop_env=env, min_start_lead_s=60).min_start_lead_ms == MINUTE_MS
    with pytest.raises(ValidationError, match="min_start_lead_s"):
        Settings(_env_file=None, drop_env=env, min_start_lead_s=59)


@pytest.mark.parametrize("bad", [86_401, 900_000, "90.5", -60, 0])
def test_the_lead_is_whole_seconds_within_a_day(bad: object) -> None:
    """A value meant as milliseconds (900000) would refuse every drop for days: refused at start-up."""
    with pytest.raises(ValidationError, match="min_start_lead_s"):
        Settings(_env_file=None, drop_env="test", min_start_lead_s=bad)
    assert Settings(_env_file=None, drop_env="test", min_start_lead_s=86_400).min_start_lead_s == 86_400


# ------------------------------------------------------------------ criterion 1: the texts name the lead
@pytest.mark.parametrize(
    ("lead_ms", "words"),
    [
        (MIN_START_LEAD_MS, "15 minutes"),
        (MINUTE_MS, "1 minute"),
        (2 * MINUTE_MS, "2 minutes"),
        (90_000, "90 seconds"),
        (1_000, "1 second"),
        (0, "0 seconds"),
        (1_500, "1500 ms"),
    ],
)
def test_lead_words(lead_ms: int, words: str) -> None:
    assert drops._lead_words(lead_ms) == words


def _refusal(caught: pytest.ExceptionInfo[ProblemError]) -> tuple[int, str | None, dict[str, Any]]:
    (error,) = caught.value.extra["errors"]
    return caught.value.status, caught.value.detail, error


def test_the_422_names_the_lead() -> None:
    """A 1-minute lead (a test environment): a start 59 s away is too soon, 60 s passes; the 422 says so."""
    with pytest.raises(ProblemError) as caught:
        drops._check_schedule(OPENS, NOW + timedelta(seconds=59), NOW, "body", lead_ms=MINUTE_MS)
    status, detail, error = _refusal(caught)
    assert (status, error["loc"], error["type"]) == (422, ["body", "startAt"], "guardrail.start_too_soon")
    assert error["msg"] == "at least 1 minute ahead"
    assert detail == "the start must be at least 1 minute away (players get notice of it)"
    drops._check_schedule(OPENS, NOW + timedelta(seconds=60), NOW, "body", lead_ms=MINUTE_MS)
    drops._check_schedule(OPENS, NOW + timedelta(minutes=5), NOW, "body", lead_ms=MINUTE_MS)


def test_the_default_texts_are_todays() -> None:
    with pytest.raises(ProblemError) as caught:
        drops._check_schedule(OPENS, NOW + timedelta(minutes=5), NOW, "body", lead_ms=MIN_START_LEAD_MS)
    _, detail, error = _refusal(caught)
    assert detail == "the start must be at least 15 minutes away (players get notice of it)"
    assert error["msg"] == "at least 15 minutes ahead"


def test_the_postpone_check_takes_the_same_lead() -> None:
    current = NOW + timedelta(seconds=30)  # the drop's start comes in 30 s
    drops.check_postpone_start(current, OPENS, NOW + timedelta(minutes=5), NOW, lead_ms=MINUTE_MS)
    with pytest.raises(ProblemError) as caught:
        drops.check_postpone_start(current, OPENS, NOW + timedelta(seconds=59), NOW, lead_ms=MINUTE_MS)
    status, detail, error = _refusal(caught)
    assert (status, error["type"], detail) == (
        422,
        "guardrail.start_too_soon",
        "the new start must be at least 1 minute away",
    )
    with pytest.raises(ProblemError):  # production's 15 minutes refuse the 5-minute start
        drops.check_postpone_start(current, OPENS, NOW + timedelta(minutes=5), NOW, lead_ms=MIN_START_LEAD_MS)


# ------------------------------------------------------------------ criterion 4: Postman
def test_postman_starts_a_drop_six_minutes_out() -> None:
    raw = (ROOT / "docs" / "postman" / "drop-staging-admin.postman_collection.json").read_text()
    collection = json.loads(raw)
    variables = {v["key"]: v["value"] for v in collection["variable"]}
    assert variables["startInMinutes"] == "6" == str(staging_drops.DEFAULT_START_IN)
    (create,) = [i for i in collection["item"] if i["name"] == "2. Create a drop (DRAFT)"]
    (pre,) = [e for e in create["event"] if e["listen"] == "prerequest"]
    script = "\n".join(pre["script"]["exec"])
    assert "pm.collectionVariables.get('startInMinutes')) || 6" in script
    assert "new Date(now + minutes * 60 * 1000)" in script
    assert "30+ min" not in script  # B25a's 15 minutes made that stale; the server's lead is the floor now
    assert int(variables["startInMinutes"]) >= staging_drops.MIN_START_IN


# ------------------------------------------------------------------ concurrency-clock NIT 4
def test_every_app_call_passes_the_lead() -> None:
    """`core.schedule`'s 15-minute default is for core's own tests: every call from `app/` names `lead_ms`, so
    no module falls back to 15 minutes silently (the server's lead is `Settings.min_start_lead_ms`)."""
    calls = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        if path.parts[-2:] == ("core", "schedule.py"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if name in ("validate_schedule", "validate_postpone"):
                    calls.append((path.relative_to(ROOT).as_posix(), {k.arg for k in node.keywords}))
    assert calls, "the scan found no call: it is broken"
    assert [where for where, keywords in calls if "lead_ms" not in keywords] == []
