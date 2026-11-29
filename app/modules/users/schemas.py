"""Bodies for `/me`, `/me/consent`, `/me/preferences` (contract `Me`, `Preferences`, `PreferencesPatch`) and
B22b's `GET /me/drops` (`MyDropRow`)."""

from __future__ import annotations

import uuid
from typing import Literal, Self

from pydantic import Field, model_validator

from app.core.handles import HandleReason
from app.modules.limits.interface import LimitsOut
from app.modules.users.service import Preferences
from app.shared.schemas import ApiInput, ApiModel, UtcMs

Locale = Literal["am", "en", "om"]


class ConsentIn(ApiInput):
    version: str = Field(min_length=1, max_length=64)
    is_adult: Literal[True]


class PreferencesPatch(ApiInput):
    locale: Locale | None = None
    show_masked_phone: bool | None = None
    reminders_enabled: bool | None = None
    sms_reminders: bool | None = None
    new_drop_alerts: bool | None = None

    @model_validator(mode="after")
    def _at_least_one_and_no_nulls(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("send at least one preference")
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("preferences can't be null")
        return self


class PreferencesOut(ApiModel):
    locale: Locale
    show_masked_phone: bool
    reminders_enabled: bool
    sms_reminders: bool
    new_drop_alerts: bool

    @classmethod
    def of(cls, prefs: Preferences) -> PreferencesOut:
        return cls(
            locale=prefs.locale,  # CHECKed in the DB; validated again here
            show_masked_phone=prefs.show_masked_phone,
            reminders_enabled=prefs.reminders_enabled,
            sms_reminders=prefs.sms_reminders,
            new_drop_alerts=prefs.new_drop_alerts,
        )


class HandleCheckOut(ApiModel):
    """B16c, `GET /handles/check`."""

    available: bool
    reason: HandleReason | Literal["TAKEN"] | None


class HandleSuggestOut(ApiModel):
    """B16c, `GET /handles/suggest`: three free handles."""

    handles: list[str] = Field(min_length=3, max_length=3)


class HandleIn(ApiInput):
    """B16e, `PATCH /me/handle`: the O13 rule is checked after (422 `HANDLE_INVALID` + `reason`)."""

    handle: str = Field(min_length=1, max_length=64)


class HandleOut(ApiModel):
    """B16e: the new handle and when the next rename is allowed."""

    handle: str
    handle_changeable_at: UtcMs


# ---------------------------------------------------------------- B22b: My drops (`MyDropRow`)
class MyDropProductOut(ApiModel):
    name: str
    image: str  # request 021: the main photo, as `DropSummary.product.image`
    image_small: str | None
    category: str
    reference_price_santim: int | None


class MyDropMineOut(ApiModel):
    bids_used: int
    max_bids: int
    spent_santim: int
    max_spend_santim: int
    is_leader: bool
    next_fee_santim: int | None


class MyDropOutcomeOut(ApiModel):
    won: bool
    refunded_santim: int
    claim_status: str | None


class MyDropRowOut(ApiModel):
    drop_id: uuid.UUID
    code: str
    status: str
    postponed_from_start_at: UtcMs | None
    start_at: UtcMs
    deadline_at: UtcMs | None
    product: MyDropProductOut
    mine: MyDropMineOut
    leader_handle: str | None
    outcome: MyDropOutcomeOut | None


class MyDropsOut(ApiModel):
    items: list[MyDropRowOut]
    next_cursor: str | None


class MeOut(ApiModel):
    user_id: uuid.UUID
    handle: str
    display_name: str | None  # B16: None for an account made by phone (contract `Me.displayName`)
    phone_masked: str
    kyc_level: int
    consent_version: str | None
    consent_required: bool
    current_consent_version: str
    preferences: PreferencesOut
    limits: LimitsOut
    break_until: UtcMs | None
    excluded_until: UtcMs | None
    free_tokens: int
    entry_fee_acknowledged: bool  # B20b (0.13.18)
    unread_notifications: int = Field(ge=0)  # B22a (0.13.19)
