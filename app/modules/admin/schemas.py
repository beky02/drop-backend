"""Admin bodies: `AdminDropCreate`, the lifecycle command body, `AdminDropRow` (openapi 0.3.0).

Request bodies are exact (`ApiInput`). The ladder and entry fee are only typed here: their ranges are
guardrails (→ 422 `LADDER_INVALID` + `reason`), checked by `modules/drops` with `core.fees` (plan D2). The
list lengths are capped only so a request stays small.
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Final, Self

from pydantic import Field, field_validator, model_validator

from app.core.clock import Phase
from app.modules.drops.interface import DraftSpec, DropView
from app.shared.redaction import scrub
from app.shared.schemas import ApiDateTime, ApiInput, ApiModel, ApiUuid, UtcMs

MAX_LIST_ITEMS = 50
# Security review L3: the redaction regex knows the usual phone spellings only. The reason is permanent
# (hash-chained audit), so refuse any run of 7+ digits with light separators (any script's digits) and emails.
_DIGIT_RUN: Final = re.compile(r"\d(?:[\s\-./_()+]{0,3}\d){6,}")


class PhaseIn(ApiInput):
    from_s: int
    reset_s: int


class AdminDropCreateIn(ApiInput):
    product_id: ApiUuid
    start_at: ApiDateTime
    registration_opens_at: ApiDateTime
    ladder_santim: list[int] = Field(max_length=MAX_LIST_ITEMS)
    entry_fee_santim: int
    phases: list[PhaseIn] = Field(max_length=MAX_LIST_ITEMS)
    max_duration_s: int
    min_registrations: int = Field(ge=1, le=1_000_000)

    def spec(self) -> DraftSpec:
        return DraftSpec(
            product_id=self.product_id,
            registration_opens_at=self.registration_opens_at,
            start_at=self.start_at,
            ladder_santim=tuple(self.ladder_santim),
            entry_fee_santim=self.entry_fee_santim,
            phases=tuple(Phase(p.from_s, p.reset_s) for p in self.phases),
            max_duration_s=self.max_duration_s,
            min_registrations=self.min_registrations,
        )


class AdminActionIn(ApiInput):
    reason: str = Field(min_length=5, max_length=500)
    approval_id: str | None = Field(default=None, max_length=64)

    @field_validator("reason")
    @classmethod
    def _no_personal_data(cls, reason: str) -> str:
        # it goes into the hash-chained audit log, which can never be erased (rule 11)
        if scrub({"reason": reason}) != {"reason": reason} or _DIGIT_RUN.search(reason) or "@" in reason:
            raise ValueError(
                "the reason must not contain phone numbers, long digit runs, emails or other personal data"
            )
        return reason

    @model_validator(mode="after")
    def _no_nulls(self) -> Self:
        if "approval_id" in self.model_fields_set and self.approval_id is None:
            raise ValueError("approvalId can't be null")
        return self


class AdminDropRowOut(ApiModel):
    id: uuid.UUID
    status: str
    product_name: str
    start_at: UtcMs
    registered_count: int
    min_registrations: int
    bid_count: int
    fees_collected_santim: int
    product_cost_santim: int
    funding_ratio: float | None = None


def funding_ratio_x10000(fees_santim: int, cost_santim: int) -> int:
    """round_half_up(fees / cost × 10 000) in integers (money review L5: 1.09995 → 1.1, not 1.0999)."""
    return (fees_santim * 20_000 + cost_santim) // (2 * cost_santim)


def admin_row(view: DropView, registered_count: int, fees_santim: int) -> dict[str, Any]:
    """`AdminDropRow` JSON. `fundingRatio` = fees / product cost rounded half-up to 4 places, from integers (a
    display ratio that never feeds money); omitted when the cost is 0. Fees are gross of dispute refunds."""
    cost = int(view.product.cost_santim)
    row = AdminDropRowOut(
        id=view.id,
        status=view.status,
        product_name=view.product.name,
        start_at=view.start_at,
        registered_count=registered_count,
        min_registrations=view.min_registrations,
        bid_count=view.last_seq,
        fees_collected_santim=fees_santim,
        product_cost_santim=cost,
        funding_ratio=None if cost == 0 else funding_ratio_x10000(fees_santim, cost) / 10_000,
    )
    body: dict[str, Any] = row.model_dump(mode="json", by_alias=True, exclude_none=True)
    return body
