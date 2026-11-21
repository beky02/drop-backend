"""Public API of modules/awards. Other modules import only this file (and `events.py`)."""

from __future__ import annotations

from app.modules.awards.service import Award, create_award

__all__ = ["Award", "create_award"]
