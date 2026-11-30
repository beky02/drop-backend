"""B26b (0.13.28, contract-keeper MINOR 4): admin create's phases are `AdminPhase` (`{fromS, resetS}`), whose
`kind` is B26c's. Until then the request refuses a `kind` on a phase (422 VALIDATION, `loc`
`["body","phases",i,"kind"]`), as the implemented view of `AdminPhase` says; the response's `Phase` has
one."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from app.modules.admin.schemas import AdminDropCreateIn


def _body(**phase: Any) -> str:
    return json.dumps(
        {
            "productId": "0190f0a0-0000-7000-8000-000000000001",
            "startAt": "2026-12-01T17:00:00.000Z",
            "registrationOpensAt": "2026-11-30T17:00:00.000Z",
            "ladderSantim": [200, 300],
            "entryFeeSantim": 1000,
            "phases": [{"fromS": 0, "resetS": 300, **phase}],
            "maxDurationS": 10800,
            "minRegistrations": 2,
        }
    )


def test_a_phase_without_kind_is_taken() -> None:
    spec = AdminDropCreateIn.model_validate_json(_body()).spec()
    assert [(p.from_s, p.reset_s) for p in spec.phases] == [(0, 300)]


def test_a_phase_kind_is_refused_until_b26c() -> None:
    with pytest.raises(ValidationError) as caught:
        AdminDropCreateIn.model_validate_json(_body(kind="WARMUP"))
    errors = [(e["loc"], e["type"]) for e in caught.value.errors()]
    assert errors == [(("phases", 0, "kind"), "extra_forbidden")]
