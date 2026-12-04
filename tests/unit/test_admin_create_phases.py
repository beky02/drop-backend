"""B26c (contract 0.13.36, B25c folded): admin create's body. Every phase is an `AdminPhase` with its `kind`
(required, one of the five; the order and the last kind are guardrails, `core.schedule.validate_phase_kinds`),
and the body is exact: `maxDurationS` (no hard stop since B26a) and `minRegistrations` (no funding gate since
B25a) are refused (422 VALIDATION, `extra_forbidden`)."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import Any, cast

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.schedule import MIN_START_LEAD_MS
from app.modules.admin.schemas import AdminDropCreateIn
from app.modules.drops.interface import create_draft
from app.shared.errors import ProblemError

PHASE: dict[str, Any] = {"fromS": 0, "resetS": 300, "kind": "FINAL"}


def _body(phase: dict[str, Any] | None = None, **extra: Any) -> str:
    return json.dumps(
        {
            "productId": "0190f0a0-0000-7000-8000-000000000001",
            "startAt": "2026-12-01T17:00:00.000Z",
            "registrationOpensAt": "2026-11-30T17:00:00.000Z",
            "ladderSantim": [200, 300],
            "entryFeeSantim": 1000,
            "phases": [PHASE if phase is None else phase],
            **extra,
        }
    )


def _errors(body: str) -> list[tuple[tuple[str | int, ...], str]]:
    with pytest.raises(ValidationError) as caught:
        AdminDropCreateIn.model_validate_json(body)
    return [(e["loc"], e["type"]) for e in caught.value.errors()]


def test_a_phase_with_its_kind_is_taken() -> None:
    spec = AdminDropCreateIn.model_validate_json(_body()).spec()
    assert [(p.from_s, p.reset_s) for p in spec.phases] == [(0, 300)] and spec.kinds == ("FINAL",)


def test_a_phase_needs_a_kind() -> None:
    assert _errors(_body({"fromS": 0, "resetS": 300})) == [(("phases", 0, "kind"), "missing")]


@pytest.mark.parametrize("kind", ["BOOST", "final", "", None, 3])
def test_an_unknown_kind_is_refused(kind: object) -> None:
    errors = _errors(_body({**PHASE, "kind": kind}))
    assert [loc for loc, _ in errors] == [("phases", 0, "kind")]


@pytest.mark.parametrize(
    "extra",
    [{"maxDurationS": 10_800}, {"maxDurationS": None}, {"minRegistrations": 2}, {"minRegistrations": 0}],
)
def test_max_duration_and_min_registrations_are_refused(extra: dict[str, Any]) -> None:
    assert _errors(_body(**extra)) == [((next(iter(extra)),), "extra_forbidden")]


def test_one_kind_per_phase_or_a_422() -> None:
    """B26c concurrency-clock NIT 1: a `DraftSpec` whose kinds don't match its phases one for one is a 422
    `guardrail.kinds_length`, never a 500 from the insert's `zip` (checked before any database work)."""
    spec = AdminDropCreateIn.model_validate_json(_body()).spec()
    bad = replace(spec, kinds=("WARMUP", "FINAL"))
    no_db = cast(AsyncConnection, None)
    with pytest.raises(ProblemError) as caught:
        asyncio.run(create_draft(no_db, bad, spec.start_at, lead_ms=MIN_START_LEAD_MS))
    assert caught.value.status == 422
    assert caught.value.extra["errors"] == [
        {
            "loc": ["body", "phases"],
            "msg": "give one kind per phase, 1 to 5",
            "type": "guardrail.kinds_length",
        }
    ]
