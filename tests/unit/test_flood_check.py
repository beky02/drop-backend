"""B13a criterion 5 (M5): the flood guard fails when the flood isn't the flood it claims to be."""

from __future__ import annotations

from typing import Any

import pytest

from tests.concurrency._flood_client import MIN_ANSWERS, flood_problems

pytestmark = pytest.mark.xfail(strict=True, reason="B13a: not built yet")

ENOUGH = MIN_ANSWERS + 50


def _flood(answers: dict[str, int], after_mark: int = 40) -> dict[str, Any]:
    return {"answers": answers, "after_mark": after_mark}


@pytest.mark.parametrize(
    ("kind", "answers"),
    [("replay", {"200": ENOUGH}), ("forged", {"400": ENOUGH}), ("forged", {"400": ENOUGH - 10, "401": 10})],
)
def test_a_real_flood_passes(kind: str, answers: dict[str, int]) -> None:
    assert flood_problems(kind, _flood(answers)) == []


@pytest.mark.parametrize(
    ("kind", "flood", "why"),
    [
        ("replay", _flood({"200": ENOUGH, "400": 3}), "only 200"),  # replays start getting refused
        ("replay", _flood({"400": ENOUGH}), "only 200"),
        ("forged", _flood({"200": ENOUGH}), "only 4xx"),  # a forged body accepted
        ("forged", _flood({"503": ENOUGH}), "only 4xx"),
        ("replay", _flood({"200": ENOUGH, "ConnectError": 5}), "transport"),
        ("forged", _flood({"ReadTimeout": ENOUGH}), "transport"),  # every request failed
        ("replay", _flood({"200": MIN_ANSWERS - 1}), "answers"),  # too thin to be a flood
        ("replay", _flood({"200": ENOUGH}, after_mark=0), "stopped"),  # over before the bid was answered
        ("replay", {"answers": {"200": ENOUGH}}, "stopped"),  # the client never saw the mark
    ],
)
def test_a_wrong_flood_fails(kind: str, flood: dict[str, Any], why: str) -> None:
    problems = flood_problems(kind, flood)
    assert any(why in p for p in problems), problems


def test_an_unknown_kind_is_refused() -> None:
    with pytest.raises(ValueError, match="kind"):
        flood_problems("other", _flood({"200": ENOUGH}))
