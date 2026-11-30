"""B22d plan D5: `PreferencesPatch.only_turns_off()`, the rule that lets a patch skip the consent gate
(withdrawing is never gated). True only when every field sent is one of the four switches and is `false`.
B22e: `homeChecklistHidden` is never one of them, either way."""

from __future__ import annotations

from typing import Any

import pytest

from app.modules.users.schemas import OPT_OUTS, PreferencesPatch

SWITCHES = ["showMaskedPhone", "remindersEnabled", "smsReminders", "newDropAlerts"]


@pytest.mark.parametrize(
    "body",
    [
        *({name: False} for name in SWITCHES),
        dict.fromkeys(SWITCHES, False),
        {"showMaskedPhone": False, "smsReminders": False},
    ],
)
def test_only_turns_off(body: dict[str, Any]) -> None:
    assert PreferencesPatch.model_validate(body).only_turns_off() is True


@pytest.mark.parametrize(
    "body",
    [
        *({name: True} for name in SWITCHES),
        {"locale": "en"},
        {"locale": "am", "showMaskedPhone": False},  # a withdrawal with something else
        {"showMaskedPhone": False, "smsReminders": True},  # one switch turned on
        {**dict.fromkeys(SWITCHES, False), "newDropAlerts": True},
        {"homeChecklistHidden": True},  # B22e: hiding a checklist withdraws nothing
        {"homeChecklistHidden": False},
        {"smsReminders": False, "homeChecklistHidden": False},
    ],
)
def test_anything_else_needs_consent(body: dict[str, Any]) -> None:
    assert PreferencesPatch.model_validate(body).only_turns_off() is False


def test_the_opt_outs_are_the_four_switches() -> None:
    """The list is closed: `locale` is never a withdrawal, and every name is a real field."""
    assert {PreferencesPatch.model_fields[name].alias for name in OPT_OUTS} == set(SWITCHES)
    assert "locale" not in OPT_OUTS
    assert "home_checklist_hidden" not in OPT_OUTS  # B22e


def test_an_unvalidated_empty_patch_is_not_off_only() -> None:
    """Fails closed: no field sent is no withdrawal (the validator refuses such a body before the route)."""
    assert PreferencesPatch.model_construct().only_turns_off() is False
