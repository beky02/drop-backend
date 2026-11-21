"""Bodies for `PUT /me/limits`, `POST /me/break` and the contract's `Limits` schema."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import Field, model_validator

from app.core.limits import MAX_DAILY_LIMIT_SANTIM, MAX_MONTHLY_LIMIT_SANTIM
from app.modules.limits.service import LimitsView
from app.shared.schemas import ApiInput, ApiModel, UtcMs


class LimitsIn(ApiInput):
    daily_limit_santim: int | None = Field(default=None, ge=0, le=MAX_DAILY_LIMIT_SANTIM)
    monthly_limit_santim: int | None = Field(default=None, ge=0, le=MAX_MONTHLY_LIMIT_SANTIM)

    @model_validator(mode="after")
    def _at_least_one_and_no_nulls(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("send dailyLimitSantim and/or monthlyLimitSantim")
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("limits can't be null")
        return self


class BreakIn(ApiInput):
    duration: Literal["24h", "7d", "30d", "6m"]


class BreakOut(ApiModel):
    break_until: UtcMs


class LimitsOut(ApiModel):
    daily_limit_santim: int
    monthly_limit_santim: int
    today_spent_santim: int
    month_spent_santim: int
    pending_daily_limit_santim: int | None
    pending_monthly_limit_santim: int | None
    pending_effective_at: UtcMs | None

    @classmethod
    def of(cls, view: LimitsView) -> LimitsOut:
        state = view.limits
        return cls(
            daily_limit_santim=state.daily,
            monthly_limit_santim=state.monthly,
            today_spent_santim=view.today_spent_santim,
            month_spent_santim=view.month_spent_santim,
            pending_daily_limit_santim=state.pending_daily,
            pending_monthly_limit_santim=state.pending_monthly,
            pending_effective_at=state.pending_effective_at,
        )
