"""Admin bodies: `AdminDropCreate`, the lifecycle command body, `AdminDropRow`, `AdminApproval`
(openapi 0.5.0); B16a's user search and test credit (0.13.5).

Request bodies are exact (`ApiInput`). The ladder and entry fee are only typed here: their ranges are
guardrails (→ 422 `LADDER_INVALID` + `reason`), checked by `modules/drops` with `core.fees` (plan D2). The
list lengths are capped only so a request stays small.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal, Self

from pydantic import Field, field_validator, model_validator

from app.core.clock import Phase
from app.core.reports import funding_ratio_x10000
from app.modules.approvals.interface import Approval
from app.modules.drops.interface import DraftSpec, DropView
from app.shared.redaction import public_text_problem
from app.shared.schemas import ApiDateTime, ApiInput, ApiModel, ApiUuid, UtcMs

MAX_LIST_ITEMS = 50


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


def audited_reason(reason: str) -> str:
    """An admin's `reason` goes into the hash-chained audit log, which can never be erased (rule 11): no
    personal data in it (a pydantic validator: ValueError → 422)."""
    problem = public_text_problem(reason)
    if problem is not None:
        raise ValueError(
            f"the reason must not contain {problem}: no phone numbers, long digit runs, emails, links or "
            "other personal data"
        )
    return reason


class AdminActionIn(ApiInput):
    reason: str = Field(min_length=5, max_length=500)
    approval_id: ApiUuid | None = None  # B07: the approval to give (pause / resume / cancel); a UUID

    @field_validator("reason")
    @classmethod
    def _no_personal_data(cls, reason: str) -> str:
        return audited_reason(reason)  # audited, and a pause or cancel reason is shown to users (B07)

    @model_validator(mode="after")
    def _no_nulls(self) -> Self:
        if "approval_id" in self.model_fields_set and self.approval_id is None:
            raise ValueError("approvalId can't be null")
        return self


class AdminPostponeIn(ApiInput):
    """`POST /admin/drops/{dropId}/postpone` (B25, ADR-013's amendment): the new start, a reason (audited,
    never shown to users) and, from the second admin, the request's `approvalId`."""

    start_at: ApiDateTime
    reason: str = Field(min_length=5, max_length=500)
    approval_id: ApiUuid | None = None

    @field_validator("reason")
    @classmethod
    def _no_personal_data(cls, reason: str) -> str:
        return audited_reason(reason)

    @model_validator(mode="after")
    def _no_nulls(self) -> Self:
        if "approval_id" in self.model_fields_set and self.approval_id is None:
            raise ValueError("approvalId can't be null")
        return self


class AdminApprovalOut(ApiModel):
    """`AdminApproval` (B07): a pause / resume / cancel / postpone request and its approval."""

    approval_id: uuid.UUID
    drop_id: uuid.UUID
    action: str
    start_at: UtcMs | None = None  # B25: postpone only (left out of the JSON for the other commands)
    status: str
    requested_by: uuid.UUID
    requested_at: UtcMs
    expires_at: UtcMs
    reason: str
    approved_by: uuid.UUID | None
    approved_at: UtcMs | None


def approval_model(approval: Approval) -> AdminApprovalOut:
    """`AdminApproval` for a drop command's approval record."""
    if approval.drop_id is None or approval.command is None:
        raise ValueError("not a drop command approval")
    return AdminApprovalOut(
        approval_id=approval.id,
        drop_id=approval.drop_id,
        action=approval.command,
        status=approval.status,
        requested_by=approval.requested_by,
        requested_at=approval.requested_at,
        expires_at=approval.expires_at,
        reason=approval.reason,
        approved_by=approval.approved_by,
        approved_at=approval.approved_at,
        start_at=approval.start_at,
    )


def _approval_json(body: dict[str, Any]) -> dict[str, Any]:
    """`startAt` is a postpone's only (a string, never null): left out for the other commands."""
    if body.get("startAt") is None:
        body.pop("startAt", None)
    return body


def approval_out(approval: Approval) -> dict[str, Any]:
    """`AdminApproval` JSON (the 202 of a pause / resume / cancel / postpone request)."""
    return _approval_json(approval_model(approval).model_dump(mode="json", by_alias=True))


class AdminDropRowOut(ApiModel):
    id: uuid.UUID
    status: str
    product_name: str
    start_at: UtcMs
    postponed_from_start_at: UtcMs | None  # B25: the first start once an admin moved it; always sent
    registered_count: int
    min_registrations: int
    bid_count: int
    fees_collected_santim: int
    product_cost_santim: int
    funding_ratio: float | None = None
    pending_approvals: list[AdminApprovalOut]


def admin_row(
    view: DropView, registered_count: int, fees_santim: int, pending: list[Approval]
) -> dict[str, Any]:
    """`AdminDropRow` JSON. `fundingRatio` = fees / product cost rounded half-up to 4 places, from integers (a
    display ratio that never feeds money); omitted when the cost is 0. Fees are gross of dispute refunds.
    `pendingApprovals` (B07): the drop's live pause / resume / cancel / postpone requests (B25: a postpone's
    with its `startAt`)."""
    cost = int(view.product.cost_santim)
    row = AdminDropRowOut(
        id=view.id,
        status=view.status,
        product_name=view.product.name,
        start_at=view.start_at,
        postponed_from_start_at=view.postponed_from_start_at,
        registered_count=registered_count,
        min_registrations=view.min_registrations,
        bid_count=view.last_seq,
        fees_collected_santim=fees_santim,
        product_cost_santim=cost,
        funding_ratio=None if cost == 0 else funding_ratio_x10000(fees_santim, cost) / 10_000,
        pending_approvals=[approval_model(a) for a in pending],
    )
    body: dict[str, Any] = row.model_dump(mode="json", by_alias=True)
    if body["fundingRatio"] is None:  # omitted when the cost is 0; nested nulls (approvedBy …) stay
        del body["fundingRatio"]
    body["pendingApprovals"] = [_approval_json(a) for a in body["pendingApprovals"]]
    return body


# ---------------------------------------------------------------- B16a: users (search, demo money)
class UserSearchIn(ApiInput):
    """`POST /admin/users/search`: the number in the body, never the URL (normalised by the route)."""

    phone: str = Field(min_length=9, max_length=16, repr=False)
    reason: str = Field(min_length=5, max_length=500)

    @field_validator("reason")
    @classmethod
    def _no_personal_data(cls, reason: str) -> str:
        return audited_reason(reason)


class DemoCreditIn(ApiInput):
    """`POST /admin/users/{userId}/test-credit` (not named Test…: pytest would try to collect it)."""

    amount_santim: int = Field(ge=100, le=100_000)
    reason: str = Field(min_length=5, max_length=500)

    @field_validator("reason")
    @classmethod
    def _no_personal_data(cls, reason: str) -> str:
        return audited_reason(reason)


class SessionsRevokeIn(ApiInput):
    """B16d: `POST /admin/users/{userId}/sessions/revoke`; the reason goes into the audit row."""

    reason: str = Field(min_length=5, max_length=500)

    @field_validator("reason")
    @classmethod
    def _no_personal_data(cls, reason: str) -> str:
        return audited_reason(reason)


class FoundUserOut(ApiModel):
    user_id: uuid.UUID
    handle: str
    status: Literal["ACTIVE", "SUSPENDED", "CLOSED"]  # users.status's CHECK
    created_at: UtcMs
    balance_santim: int


class UserSearchOut(ApiModel):
    user: FoundUserOut | None


class DemoCreditOut(ApiModel):
    entry_id: uuid.UUID
    balance_after_santim: int
