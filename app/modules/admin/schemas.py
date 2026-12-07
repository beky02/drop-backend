"""Admin bodies: `AdminDropCreate`, the lifecycle command body, `AdminDropRow`, `AdminApproval`
(openapi 0.5.0); B16a's user search and test credit (0.13.5); B29's catalogue product (0.13.33), B33's kits
(0.13.41), B34a's polls (0.13.43), B36's prize content (0.13.45).

Request bodies are exact (`ApiInput`). The ladder and entry fee are only typed here: their ranges are
guardrails (→ 422 `LADDER_INVALID` + `reason`), checked by `modules/drops` with `core.fees` (plan D2). The
list lengths are capped only so a request stays small.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

from app.core.clock import Phase, from_ms, to_ms
from app.core.polls import MAX_OPTIONS as POLL_MAX_OPTIONS
from app.core.polls import MIN_OPTIONS as POLL_MIN_OPTIONS
from app.core.reports import funding_ratio_x10000
from app.core.schedule import PhaseKind
from app.modules.approvals.interface import Approval
from app.modules.drops.interface import (
    DESCRIPTION_BREAKS_MAX,
    DESCRIPTION_MAX,
    FACT_LABEL_MAX,
    FACT_VALUE_MAX,
    HIGHLIGHT_LINE_MAX,
    HIGHLIGHT_TITLE_MAX,
    HIGHLIGHTS_MAX,
    IDEA_MAX,
    IDEAS_MAX,
    IMAGE_URL_PATTERN,
    ITEM_QTY_MAX,
    KEY_FACTS_MAX,
    KIT_MAX_ITEMS,
    KIT_MIN_ITEMS,
    MAX_URL,
    NOTE_MAX,
    CatalogueProduct,
    DraftSpec,
    DropView,
    Highlight,
    HighlightOut,
    KeyFact,
    KeyFactOut,
    KitItem,
    KitItemOut,
    ProductCategory,
    ProductContent,
    ProductKind,
    ProductSpec,
    content_fields,
    kit_item_out,
)
from app.modules.polls.interface import MAX_SPAN as POLL_MAX_SPAN
from app.modules.polls.interface import Poll, PollSpec, public_poll
from app.shared.redaction import public_text_problem
from app.shared.schemas import ApiDateTime, ApiInput, ApiModel, ApiUuid, UtcMs

MAX_LIST_ITEMS = 50


class PhaseIn(ApiInput):
    """`AdminPhase` (B26c, 0.13.36): every phase names its kind; the order and the last kind are guardrails
    (`core.schedule.validate_phase_kinds`), an unknown value is this schema's 422."""

    from_s: int
    reset_s: int
    kind: PhaseKind


class AdminDropCreateIn(ApiInput):
    """B26c (with B25c, 0.13.36): no `maxDurationS` (no hard stop since B26a) and no `minRegistrations` (no
    funding gate since B25a): the body is exact, so either is a 422."""

    product_id: ApiUuid
    start_at: ApiDateTime
    registration_opens_at: ApiDateTime
    ladder_santim: list[int] = Field(max_length=MAX_LIST_ITEMS)
    entry_fee_santim: int
    phases: list[PhaseIn] = Field(max_length=MAX_LIST_ITEMS)

    def spec(self) -> DraftSpec:
        return DraftSpec(
            product_id=self.product_id,
            registration_opens_at=self.registration_opens_at,
            start_at=self.start_at,
            ladder_santim=tuple(self.ladder_santim),
            entry_fee_santim=self.entry_fee_santim,
            phases=tuple(Phase(p.from_s, p.reset_s) for p in self.phases),
            kinds=tuple(p.kind for p in self.phases),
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


# ---------------------------------------------------------------- B29: catalogue products
MAX_SPECS = 30
MAX_SANTIM = 1_000_000_000  # ETB 10 M: a product price, not a ledger amount


# B33 security review MINOR 1 (B29 NIT 7): links `public_text_problem` lets through, now on every list card
# through kit items: a contact handle's host, a script scheme, a bare domain with a common top-level domain.
# "2.5L", "v1.2", "Wi-Fi 6" and "55-inch TV" still pass.
_BARE_LINK = re.compile(
    r"(?i)\b(?:t|wa|telegram)\.me\b|\b(?:javascript|vbscript):"
    r"|\b[a-z0-9-]{2,}\.(?:com|net|org|et|me|io|ly|app|link|info|biz|xyz|gg|co)\b"
)
MAX_MARKS_IN_A_ROW = 2  # B33 security NIT 1: no script these names use stacks more combining marks
# B33 security NIT 1: Hangul fillers (their NFKC forms are letters) count as no letter
_FILLERS = frozenset("\u115f\u1160\u3164\uffa0")


def public_text(value: str) -> str:
    """B29 (plan D3): a product text every user sees: no blanks at either end, no personal data, links or
    control characters (`public_text_problem`). B33: no bare-domain link or contact handle (`_BARE_LINK`), no
    run of more than `MAX_MARKS_IN_A_ROW` combining marks."""
    if value != value.strip():
        raise ValueError("no leading or trailing blanks")
    problem = public_text_problem(value) or ("a link" if _BARE_LINK.search(value) else None)
    if problem is not None:
        raise ValueError(
            f"the text must not contain {problem}: no phone numbers, long digit runs, emails, links or other "
            "personal data"
        )
    run = 0
    for c in value:
        run = run + 1 if unicodedata.category(c) in ("Mn", "Me") else 0
        if run > MAX_MARKS_IN_A_ROW:
            raise ValueError("too many combining marks in a row")
    return value


def shows_a_word(value: str) -> str:
    """B33 security NIT 1: a name (a product's, a kit item's) shows at least one letter or digit, never only
    blank-looking characters (fillers, braille blanks, marks). B36 security M1: the prize content's texts
    too."""
    shown = unicodedata.normalize("NFKC", value)
    if not any(unicodedata.category(c)[0] in "LN" and c not in _FILLERS for c in shown):
        raise ValueError("needs a letter or a digit")
    return value


def single_line(value: str) -> str:
    """B29 security MINOR 1: a name, a spec or a reference fills one line (a product name goes into notices,
    inbox rows, ledger labels and the share title, where a line break would fake a second line). U+2028 and
    U+2029 too (Zl, Zp: contract-keeper MINOR 2); the other breaks are control characters (`public_text`)."""
    if "\n" in value or "\r" in value or any(unicodedata.category(c) in ("Zl", "Zp") for c in value):
        raise ValueError("one line only: no line breaks")
    return value


PublicText = AfterValidator(public_text)
SingleLine = AfterValidator(single_line)
ShowsAWord = AfterValidator(shows_a_word)
Name = Annotated[str, StringConstraints(min_length=1, max_length=120), PublicText, SingleLine, ShowsAWord]
SpecKey = Annotated[str, StringConstraints(min_length=1, max_length=60), PublicText, SingleLine]
SpecValue = Annotated[str, StringConstraints(min_length=1, max_length=300), PublicText, SingleLine]
Line500 = Annotated[str, StringConstraints(min_length=1, max_length=500), PublicText, SingleLine]


def few_breaks(value: str) -> str:
    """B36: a description may break lines with LF only (no CR, U+2028/9), at most `DESCRIPTION_BREAKS_MAX`
    times; the other control characters are `public_text`'s."""
    if "\r" in value or any(unicodedata.category(c) in ("Zl", "Zp") for c in value):
        raise ValueError("line breaks are \\n only")
    if value.count("\n") > DESCRIPTION_BREAKS_MAX:
        raise ValueError(f"at most {DESCRIPTION_BREAKS_MAX} line breaks")
    return value


# B36: the prize content's texts show a letter or a digit (security M1: never a blank-looking tile)
Description = Annotated[
    str,
    StringConstraints(min_length=1, max_length=DESCRIPTION_MAX),
    PublicText,
    AfterValidator(few_breaks),
    ShowsAWord,
]
# B36: one-line public texts (a key fact, a highlight, an idea, an item note)
FactValue = Annotated[
    str, StringConstraints(min_length=1, max_length=FACT_VALUE_MAX), PublicText, SingleLine, ShowsAWord
]
FactLabel = Annotated[
    str, StringConstraints(min_length=1, max_length=FACT_LABEL_MAX), PublicText, SingleLine, ShowsAWord
]
HighlightTitle = Annotated[
    str, StringConstraints(min_length=1, max_length=HIGHLIGHT_TITLE_MAX), PublicText, SingleLine, ShowsAWord
]
HighlightLine = Annotated[
    str, StringConstraints(min_length=1, max_length=HIGHLIGHT_LINE_MAX), PublicText, SingleLine, ShowsAWord
]
Idea = Annotated[
    str, StringConstraints(min_length=1, max_length=IDEA_MAX), PublicText, SingleLine, ShowsAWord
]
Note = Annotated[
    str, StringConstraints(min_length=1, max_length=NOTE_MAX), PublicText, SingleLine, ShowsAWord
]
Text500 = Annotated[str, StringConstraints(min_length=1, max_length=500), PublicText]
Text2000 = Annotated[str, StringConstraints(min_length=1, max_length=2000), PublicText]
ImageUrl = Annotated[str, StringConstraints(max_length=MAX_URL, pattern=IMAGE_URL_PATTERN)]
Santim0 = Annotated[int, Field(ge=0, le=MAX_SANTIM)]


class KitItemIn(ApiInput):
    """`KitItem` (B33): a whole `qty` 1–99 of a `name` with a product name's rules (`Name`). B36: an optional
    `note`, `valueSantim` (the row's total) and `imageSmall` (its host checked by `modules/drops`)."""

    qty: int = Field(ge=1, le=ITEM_QTY_MAX)
    name: Name
    note: Note | None = None
    value_santim: Santim0 | None = None
    image_small: ImageUrl | None = None


class KeyFactIn(ApiInput):
    """`KeyFact` (B36)."""

    value: FactValue
    label: FactLabel


class HighlightIn(ApiInput):
    """`Highlight` (B36)."""

    title: HighlightTitle
    line: HighlightLine


class AdminProductCreateIn(ApiInput):
    """`AdminProductCreate` (B29). The image hosts are checked by `modules/drops` (`PRODUCT_IMAGE_HOSTS`).
    B33: a KIT has 2–12 `items`, a PRODUCT none (`_kit_items`: 422 at `[body, items]`), as 0025's CHECKs."""

    name: Name
    specs: dict[SpecKey, SpecValue] = Field(default_factory=dict, max_length=MAX_SPECS)
    condition: Literal["NEW", "USED", "REFURBISHED"]
    category: ProductCategory
    cost_santim: Santim0
    reference_price_santim: Santim0 | None = None  # B36: before `items`, whose values add up to it
    kind: ProductKind = "PRODUCT"  # before `items`: `_kit_items` reads it
    # `validate_default`: a KIT sent without `items` meets `_kit_items` too
    items: list[KitItemIn] = Field(default_factory=list, max_length=KIT_MAX_ITEMS, validate_default=True)
    reference_source: Line500 | None = None
    retailer_reference: Line500 | None = None
    images: list[ImageUrl] = Field(min_length=1, max_length=10)
    image_small: ImageUrl | None = None
    image_medium: ImageUrl | None = None
    warranty: Text500 | None = None
    delivery_terms: Text2000 | None = None
    stock: int = Field(default=1, ge=0, le=1_000_000)
    # B36 (0.13.45): the prize content. After `kind`, `items`, `images`, `image_small`: the checks read them
    images_small: list[ImageUrl] = Field(default_factory=list, max_length=10)
    description: Description | None = None
    key_facts: list[KeyFactIn] = Field(default_factory=list, max_length=KEY_FACTS_MAX)
    highlights: list[HighlightIn] = Field(default_factory=list, max_length=HIGHLIGHTS_MAX)
    business_ideas: list[Idea] = Field(default_factory=list, max_length=IDEAS_MAX)

    @field_validator("items")
    @classmethod
    def _kit_items(cls, items: list[KitItemIn], info: ValidationInfo) -> list[KitItemIn]:
        """B33: the count follows `kind` (a `kind` that failed its own check isn't in `info.data`: its 422 is
        enough). B36: every item has `valueSantim` or none does; when all do, they add up to
        `referencePriceSantim` (a null reference price can't match). A reference price that failed its own
        check isn't in `info.data`: its 422 is enough."""
        kind = info.data.get("kind")
        if kind == "KIT" and len(items) < KIT_MIN_ITEMS:
            raise ValueError(f"a KIT has {KIT_MIN_ITEMS} to {KIT_MAX_ITEMS} items")
        if kind == "PRODUCT" and items:
            raise ValueError("a PRODUCT has no items: make it a KIT")
        valued = [i.value_santim for i in items if i.value_santim is not None]
        if valued and len(valued) < len(items):
            raise ValueError("give every item a valueSantim, or none")
        if valued and "reference_price_santim" in info.data:
            reference = info.data["reference_price_santim"]
            if reference is None or sum(valued) != reference:
                raise ValueError("the items' valueSantim must add up to referencePriceSantim")
        return items

    @field_validator("images_small")
    @classmethod
    def _small_images(cls, small: list[str], info: ValidationInfo) -> list[str]:
        """B36: none, or one per image in `images`' order, and then the first is `imageSmall`, which must be
        given (contract-keeper MINOR 3: the contract's "the first is `imageSmall`" holds for every product). A
        field that failed its own check isn't in `info.data`: its 422 is enough."""
        if not small:
            return small
        images = info.data.get("images")
        if images is not None and len(small) != len(images):
            raise ValueError("imagesSmall has one entry per image in images, or none")
        if "image_small" in info.data and small[0] != info.data["image_small"]:
            raise ValueError("imagesSmall's first entry must equal imageSmall (send imageSmall too)")
        return small

    @field_validator("highlights")
    @classmethod
    def _product_highlights(cls, highlights: list[HighlightIn], info: ValidationInfo) -> list[HighlightIn]:
        """B36: PRODUCT only."""
        if highlights and info.data.get("kind") == "KIT":
            raise ValueError("a KIT has no highlights: use keyFacts or businessIdeas")
        return highlights

    @field_validator("business_ideas")
    @classmethod
    def _kit_ideas(cls, ideas: list[str], info: ValidationInfo) -> list[str]:
        """B36: KIT only."""
        if ideas and info.data.get("kind") == "PRODUCT":
            raise ValueError("a PRODUCT has no businessIdeas: make it a KIT")
        return ideas

    def spec(self) -> ProductSpec:
        return ProductSpec(
            name=self.name,
            specs=dict(self.specs),
            condition=self.condition,
            category=self.category,
            kind=self.kind,
            items=tuple(
                KitItem(
                    qty=i.qty,
                    name=i.name,
                    note=i.note,
                    value_santim=i.value_santim,
                    image_small=i.image_small,
                )
                for i in self.items
            ),
            cost_santim=self.cost_santim,
            reference_price_santim=self.reference_price_santim,
            reference_source=self.reference_source,
            retailer_reference=self.retailer_reference,
            images=tuple(self.images),
            image_small=self.image_small,
            image_medium=self.image_medium,
            warranty=self.warranty,
            delivery_terms=self.delivery_terms,
            stock=self.stock,
            content=ProductContent(
                description=self.description,
                key_facts=tuple(KeyFact(value=f.value, label=f.label) for f in self.key_facts),
                highlights=tuple(Highlight(title=h.title, line=h.line) for h in self.highlights),
                business_ideas=tuple(self.business_ideas),
                images_small=tuple(self.images_small),
            ),
        )


class AdminProductOut(ApiModel):
    """`AdminProduct` (B29): every member sent, null where the catalogue has none. B33: `kind`, `items`."""

    id: uuid.UUID
    name: str
    specs: dict[str, str]
    condition: str
    category: str
    kind: str
    items: list[KitItemOut]
    cost_santim: int
    reference_price_santim: int | None
    reference_source: str | None
    retailer_reference: str | None
    images: list[str]
    image_small: str | None
    image_medium: str | None
    warranty: str | None
    delivery_terms: str | None
    stock: int
    created_at: UtcMs
    drop_count: int
    # B36 (0.13.45), as `Product`'s
    images_small: list[str]
    description: str | None
    key_facts: list[KeyFactOut]
    highlights: list[HighlightOut]
    business_ideas: list[str]


def product_out(product: CatalogueProduct) -> dict[str, Any]:
    """`AdminProduct` JSON."""
    return AdminProductOut(
        id=product.id,
        name=product.name,
        specs=dict(product.specs),
        condition=product.condition,
        category=product.category,
        kind=product.kind,
        items=[kit_item_out(i) for i in product.items],
        cost_santim=int(product.cost_santim),
        reference_price_santim=None
        if product.reference_price_santim is None
        else int(product.reference_price_santim),
        reference_source=product.reference_source,
        retailer_reference=product.retailer_reference,
        images=list(product.images),
        image_small=product.image_small,
        image_medium=product.image_medium,
        warranty=product.warranty,
        delivery_terms=product.delivery_terms,
        stock=product.stock,
        created_at=product.created_at,
        drop_count=product.drop_count,
        **content_fields(product.content),
    ).model_dump(mode="json", by_alias=True)


# ---------------------------------------------------------------- B34a: polls
class AdminPollOptionIn(ApiInput):
    label: Name  # a product name's rules (B29, B33): one line, a letter or a digit, no personal data or links


class AdminPollCreateIn(ApiInput):
    """`AdminPollCreate` (B34a, plan D7): 2–6 options with distinct labels (ignoring case, spacing and
    look-alike forms: 422 at `[body, options]`); `opensAt < endsAt <= opensAt + 90 days` (422 at
    `[body, endsAt]`). `endsAt` after the database clock is `modules/polls`' check (it reads the clock). Times
    are kept to the millisecond."""

    title: Name
    opens_at: ApiDateTime
    ends_at: ApiDateTime
    options: list[AdminPollOptionIn] = Field(min_length=POLL_MIN_OPTIONS, max_length=POLL_MAX_OPTIONS)

    @field_validator("ends_at")
    @classmethod
    def _after_the_opening(cls, ends_at: datetime, info: ValidationInfo) -> datetime:
        opens_at = info.data.get("opens_at")  # absent when its own check failed: that 422 is enough
        if opens_at is not None and not _ms(opens_at) < _ms(ends_at) <= _ms(opens_at) + POLL_MAX_SPAN:
            raise ValueError("endsAt comes after opensAt, at most 90 days after it")
        return ends_at

    @field_validator("options")
    @classmethod
    def _distinct_labels(cls, options: list[AdminPollOptionIn]) -> list[AdminPollOptionIn]:
        """Two labels that look the same split the vote (security review n2): compared as players see them,
        NFKC, case folded, runs of spaces as one (`Galaxy  A17`, a no-break space, a fullwidth letter)."""
        seen = [" ".join(unicodedata.normalize("NFKC", o.label).casefold().split()) for o in options]
        if len(set(seen)) != len(seen):
            raise ValueError("each option needs its own label (ignoring case, spacing and look-alike forms)")
        return options

    def spec(self) -> PollSpec:
        return PollSpec(
            title=self.title,
            opens_at=_ms(self.opens_at),
            ends_at=_ms(self.ends_at),
            labels=tuple(o.label for o in self.options),
        )


def _ms(value: datetime) -> datetime:
    """Floored to the millisecond, as every clock column is kept (0026's CHECKs)."""
    return from_ms(to_ms(value))


class AdminPollOptionOut(ApiModel):
    id: uuid.UUID
    label: str
    votes: int
    percent: int


class AdminPollOut(ApiModel):
    """`AdminPoll` (B34a): `Poll`'s members, the status by the database clock, the times."""

    id: uuid.UUID
    title: str
    status: Literal["DRAFT", "OPEN", "CLOSED"]
    opens_at: UtcMs
    ends_at: UtcMs
    opened_at: UtcMs | None
    closed_at: UtcMs | None
    created_at: UtcMs
    total_votes: int
    options: list[AdminPollOptionOut]


def admin_poll_out(poll: Poll, now: datetime) -> dict[str, Any]:
    """`AdminPoll` JSON at `now` (the database clock): an OPEN poll past its end reads CLOSED, closed at its
    end."""
    status = poll.status_at(now)
    closed_at = poll.closed_at if poll.closed_at is not None or status != "CLOSED" else poll.ends_at
    shares = public_poll(poll)["options"]
    return AdminPollOut(
        id=poll.id,
        title=poll.title,
        status=status,
        opens_at=poll.opens_at,
        ends_at=poll.ends_at,
        opened_at=poll.opened_at,
        closed_at=closed_at,
        created_at=poll.created_at,
        total_votes=poll.total_votes,
        options=[
            AdminPollOptionOut(id=o.id, label=o.label, votes=o.votes, percent=s["percent"])
            for o, s in zip(poll.options, shares, strict=True)
        ],
    ).model_dump(mode="json", by_alias=True)
