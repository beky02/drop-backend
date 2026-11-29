"""Bodies for the inbox (contract `Notification`, `GET /me/notifications`, `POST /me/notifications/read`). The
routes live in `modules/users/router.py` with the other `/me/*` routes (B22a plan D10)."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, Field, StrictBool, WithJsonSchema, model_validator

from app.shared.schemas import ApiInput, ApiModel, ApiUuid, UtcMs

NotificationType = Literal[
    "OUTBID",
    "PRIZE_WAITING",
    "DROP_STARTING",
    "WINNER_ANNOUNCED",
    "DROP_CANCELLED",
    "DROP_POSTPONED",
    "CLAIM_UPDATE",
    "DEMO_CREDIT",
]


def _true(value: bool) -> bool:
    if value is not True:
        raise ValueError("must be true")
    return value


# A strict boolean that must be true (as B20b's `AckTrue`: `Literal[True]` would take `1` and `1.0`). B22d
# moves both into `app/shared/schemas.py` (BACKLOG §4 "### B22d", from B22b's split).
_StrictTrue = Annotated[StrictBool, AfterValidator(_true), WithJsonSchema({"type": "boolean", "const": True})]


class ReadIn(ApiInput):
    """`{ids}` (1–100 unique notification ids) or `{all: true, upTo}`, exactly one of the two (plan D13)."""

    ids: list[ApiUuid] | None = Field(default=None, min_length=1, max_length=100)
    mark_all: _StrictTrue | None = Field(default=None, alias="all")
    up_to: ApiUuid | None = None

    @model_validator(mode="after")
    def _one_shape(self) -> Self:
        sent = self.model_fields_set
        if sent == {"ids"}:
            if self.ids is None:
                raise ValueError("ids can't be null")
            if len(set(self.ids)) != len(self.ids):
                raise ValueError("ids must be unique")
            return self
        if sent == {"mark_all", "up_to"}:
            if self.mark_all is not True or self.up_to is None:
                raise ValueError("send {all: true, upTo: <id>}")
            return self
        raise ValueError("send either {ids} or {all: true, upTo}")


class NotificationParamsOut(ApiModel):
    """Only the keys the notice's type uses are sent (the route serialises with `exclude_unset`)."""

    handle: str | None = None
    amount_santim: int | None = None
    start_at: UtcMs | None = None
    previous_start_at: UtcMs | None = None
    next_fee_santim: int | None = None
    status: str | None = None

    @classmethod
    def of(cls, stored: dict[str, Any]) -> NotificationParamsOut:
        return cls.model_validate(stored)


class NotificationOut(ApiModel):
    id: uuid.UUID
    type: NotificationType
    created_at: UtcMs
    read_at: UtcMs | None
    drop_id: uuid.UUID | None
    drop_code: str | None
    product_name: str | None
    params: NotificationParamsOut


class InboxOut(ApiModel):
    items: list[NotificationOut] = Field(max_length=50)
    next_cursor: str | None
    unread_count: int = Field(ge=0)
