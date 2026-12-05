"""Bodies for `/me`, `/me/consent`, `/me/preferences` (contract `Me`, `Preferences`, `PreferencesPatch`) and
B22b's `GET /me/drops` (`MyDropRow`)."""

from __future__ import annotations

import uuid
from typing import Final, Literal, Self

from pydantic import Field, model_validator

from app.core.handles import HandleReason
from app.modules.limits.interface import LimitsOut
from app.modules.polls.interface import PollChoiceOut
from app.modules.users.service import Preferences, Verification
from app.shared.schemas import AckTrue, ApiInput, ApiModel, UtcMs

Locale = Literal["am", "en", "om"]


class ConsentIn(ApiInput):
    version: str = Field(min_length=1, max_length=64)
    is_adult: AckTrue  # B22g: the 18+ tick is a JSON `true` (not `1` or `1.0`)


# B22d: the switches a patch may turn off without the current consent (withdrawing is never gated: the
# contract's consent gate). `locale` is not one: changing it is not a withdrawal. Nor is B22e's
# `home_checklist_hidden`: hiding Home's checklist (or showing it again) withdraws nothing.
OPT_OUTS: Final = frozenset({"show_masked_phone", "reminders_enabled", "sms_reminders", "new_drop_alerts"})


class PreferencesPatch(ApiInput):
    locale: Locale | None = None
    show_masked_phone: bool | None = None
    reminders_enabled: bool | None = None
    sms_reminders: bool | None = None
    new_drop_alerts: bool | None = None
    home_checklist_hidden: bool | None = None  # B22e: not in OPT_OUTS (needs the current consent)

    @model_validator(mode="after")
    def _at_least_one_and_no_nulls(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("send at least one preference")
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("preferences can't be null")
        return self

    def only_turns_off(self) -> bool:
        """B22d: every field sent is one of `OPT_OUTS` and is `False` (the bool, never a falsy stand-in), so
        the patch needs no consent. Fails closed: an empty set of fields is not a patch (the validator refuses
        it)."""
        sent = self.model_fields_set
        return bool(sent) and sent <= OPT_OUTS and all(getattr(self, name) is False for name in sent)


class PreferencesOut(ApiModel):
    locale: Locale
    show_masked_phone: bool
    reminders_enabled: bool
    sms_reminders: bool
    new_drop_alerts: bool
    home_checklist_hidden: bool  # B22e (0.13.29)

    @classmethod
    def of(cls, prefs: Preferences) -> PreferencesOut:
        return cls(
            locale=prefs.locale,  # CHECKed in the DB; validated again here
            show_masked_phone=prefs.show_masked_phone,
            reminders_enabled=prefs.reminders_enabled,
            sms_reminders=prefs.sms_reminders,
            new_drop_alerts=prefs.new_drop_alerts,
            home_checklist_hidden=prefs.home_checklist_hidden,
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


OpenClaimStatus = Literal[
    "UNCLAIMED",
    "DETAILS_CONFIRMED",
    "CALLING",
    "UNREACHABLE",
    "CALLBACK_REQUESTED",
    "DELIVERY_AGREED",
    "OUT_FOR_DELIVERY",
]


class PendingClaimOut(ApiModel):
    """B22d, `Me.pendingClaim`: the claim's status only, never its personal fields."""

    drop_id: uuid.UUID
    code: str = Field(pattern=r"^DR-[0-9A-HJKMNP-TV-Z]{5}$")  # `DropSummary.code`'s (0015's CHECK)
    product_name: str
    status: OpenClaimStatus  # `Claim.status` not ended (contract-keeper NIT 4)
    claim_deadline: UtcMs


class MeStatsOut(ApiModel):
    """B22e, `Me.stats`: the caller's own counts (`me_stats.read`)."""

    drops_joined: int = Field(ge=0)
    wins: int = Field(ge=0)
    month_wins: int = Field(ge=0)


class MeOnboardingOut(ApiModel):
    """B22e, `Me.onboarding` (O42): Home's 2-step "Get started"."""

    drop_joined: bool
    checklist_hidden: bool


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
    phone_masked_own: str  # B22d (0.13.26): the owner's own mask, last 3 digits (O15), only in their own /me
    verification: Verification  # B22d
    pending_claim: PendingClaimOut | None  # B22d
    handle_changeable_at: UtcMs  # B22d: the 30-day rule (`core.handles.next_handle_change`), else now
    stats: MeStatsOut  # B22e (0.13.29)
    onboarding: MeOnboardingOut  # B22e
    open_poll_choice: PollChoiceOut | None  # B34b (0.13.44): the caller's own vote in the current poll
