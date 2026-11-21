"""HTTP shapes of modules/live (contract `POST /live/ticket`)."""

from __future__ import annotations

from app.shared.schemas import ApiModel


class TicketOut(ApiModel):
    ticket: str
    url: str
    expires_at: str
