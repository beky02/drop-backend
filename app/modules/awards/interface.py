"""Public API of modules/awards. Other modules import only this file (and `events.py`)."""

from __future__ import annotations

from app.modules.awards.service import (
    Award,
    AwardState,
    awards_of,
    create_award,
    get_award,
    lock_award,
    set_fulfilment,
    set_photo_consent,
    set_public_photo,
    unclaimed_past_deadline,
)

__all__ = [
    "Award",
    "AwardState",
    "awards_of",
    "create_award",
    "get_award",
    "lock_award",
    "set_fulfilment",
    "set_photo_consent",
    "set_public_photo",
    "unclaimed_past_deadline",
]
