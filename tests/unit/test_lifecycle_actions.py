"""B25a: the engine's actions, without the funding gate (O6, the owner, 1 Dec 2026)."""

from __future__ import annotations

from typing import get_args

import app.modules.lifecycle.interface as lifecycle
from app.modules.lifecycle.interface import Action
from app.modules.lifecycle.service import _ACTIONS


def test_no_gate_action() -> None:
    """The engine starts, closes and announces `phase.soon`: no "gate" action, no `check_funding`, and every
    action it can list (`due_work`) is one `run_action` runs."""
    assert get_args(Action) == ("start", "close", "phase_soon")
    assert set(_ACTIONS) == set(get_args(Action))
    assert not hasattr(lifecycle, "check_funding")
