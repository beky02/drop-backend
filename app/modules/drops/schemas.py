"""Contract schemas `DropSummary`, `DropDetail`, `Product`, `Phase` and the share body (openapi 0.3.0; B19a's
code and catalogue fields, 0.13.7; B20a's `joinOpen`; B26b's `Phase.kind`, 0.13.28: always sent, null only for
a drop of 6–8 phases; B33's product `kind` and `items` and the summary's `maxSpendSantim`, 0.13.41; B36's
prize content, the kit items' note, value and picture and `DropDetail.joinedLastHour`, 0.13.45).

`to_json` drops the members the contract makes optional and non-nullable when there is no value:
`isRegistered` (only with a valid token), `product.deliveryTerms`, and (B19a) `product.imageSmall` /
`product.imageMedium` (the client shows `image` then).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from app.core.schedule import PhaseKind, kind_at
from app.modules.drops.products import KitItem, ProductContent, ProductKind
from app.modules.drops.service import DropView
from app.shared.schemas import ApiModel, UtcMs


class KitItemOut(ApiModel):
    qty: int
    name: str
    note: str | None  # B36 (0.13.45): always sent, null when absent
    value_santim: int | None
    image_small: str | None


class KeyFactOut(ApiModel):
    value: str
    label: str


class HighlightOut(ApiModel):
    title: str
    line: str


class PhaseOut(ApiModel):
    from_s: int
    reset_s: int
    kind: PhaseKind | None


class ProductSummaryOut(ApiModel):
    name: str
    image: str
    image_small: str | None
    image_medium: str | None
    category: str
    kind: ProductKind  # B33 (0.13.41)
    items: list[KitItemOut]
    reference_price_santim: int | None


class ProductOut(ProductSummaryOut):
    id: uuid.UUID
    images: list[str]
    specs: dict[str, str]
    condition: str
    warranty: str | None
    reference_source: str | None
    retailer_reference: str | None
    delivery_terms: str | None
    # B36 (0.13.45): always sent (null / [])
    images_small: list[str]
    description: str | None
    key_facts: list[KeyFactOut]
    highlights: list[HighlightOut]
    business_ideas: list[str]


class DropSummaryOut(ApiModel):
    id: uuid.UUID
    code: str
    status: str
    start_at: UtcMs
    postponed_from_start_at: UtcMs | None  # B25: the first start once an admin moved it; always sent
    registration_opens_at: UtcMs
    join_open: bool
    deadline_at: UtcMs | None
    product: ProductSummaryOut
    entry_fee_santim: int
    registered_count: int
    max_spend_santim: int  # B33 (0.13.41): on every summary; `core.fees.max_spend`, the cap the bids enforce
    bid_count: int
    winner_handle: str | None
    is_registered: bool | None = None


class DropDetailOut(DropSummaryOut):
    product: ProductOut
    ladder_santim: list[int]
    phases: list[PhaseOut]
    max_duration_s: None  # deprecated, always null (B26c, contract 0.13.36: no hard stop since B26a)
    joined_last_hour: int  # B36 (0.13.45): ACTIVE registrations of the last 60 min by the DB clock
    registration_closes_at: UtcMs


class DropPageOut(ApiModel):
    items: list[DropSummaryOut]
    next_cursor: str | None


class ShareOut(ApiModel):
    url: str
    text: str


def _image(view: DropView) -> str:
    """`Product.image` is a required URI. Create and publish refuse a product with no image and public reads
    hide one, so getting here is a programming error: never an empty string on the wire."""
    if not view.product.images:
        raise RuntimeError("drop response for a product with no image")
    return view.product.images[0]


def kit_item_out(item: KitItem) -> KitItemOut:
    """`KitItem` (B33; B36: the note, value and picture, null when absent)."""
    return KitItemOut(
        qty=item.qty,
        name=item.name,
        note=item.note,
        value_santim=item.value_santim,
        image_small=item.image_small,
    )


def content_fields(content: ProductContent) -> dict[str, Any]:
    """B36: `Product`'s (and `AdminProduct`'s) content members."""
    return {
        "images_small": list(content.images_small),
        "description": content.description,
        "key_facts": [KeyFactOut(value=f.value, label=f.label) for f in content.key_facts],
        "highlights": [HighlightOut(title=h.title, line=h.line) for h in content.highlights],
        "business_ideas": list(content.business_ideas),
    }


def _items(view: DropView) -> list[KitItemOut]:
    """B33: a kit's items in order (none for a product)."""
    return [kit_item_out(i) for i in view.product.items]


def _summary_fields(
    view: DropView,
    registered_count: int,
    winner_handles: Mapping[uuid.UUID, str],
    is_registered: bool | None,
    now: datetime,
) -> dict[str, Any]:
    winner = view.winner_user_id
    return {
        "id": view.id,
        "code": view.code,
        "status": view.status,
        "start_at": view.start_at,
        "postponed_from_start_at": view.postponed_from_start_at,
        "registration_opens_at": view.registration_opens_at,
        "join_open": view.join_open(now),
        "deadline_at": view.deadline_at,
        "entry_fee_santim": view.entry_fee_santim,
        "registered_count": registered_count,
        "max_spend_santim": view.max_spend_santim,
        "bid_count": view.last_seq,
        "winner_handle": None if winner is None else winner_handles.get(winner),
        "is_registered": is_registered,
    }


def summary_out(
    view: DropView,
    registered_count: int,
    winner_handles: Mapping[uuid.UUID, str],
    is_registered: bool | None = None,
    *,
    now: datetime,
) -> DropSummaryOut:
    """`now` is the DB clock (`joinOpen`)."""
    return DropSummaryOut(
        **_summary_fields(view, registered_count, winner_handles, is_registered, now),
        product=ProductSummaryOut(
            name=view.product.name,
            image=_image(view),
            image_small=view.product.image_small,
            image_medium=view.product.image_medium,
            category=view.product.category,
            kind=view.product.kind,
            items=_items(view),
            reference_price_santim=view.product.reference_price_santim,
        ),
    )


def detail_out(
    view: DropView,
    registered_count: int,
    winner_handles: Mapping[uuid.UUID, str],
    is_registered: bool | None = None,
    *,
    now: datetime,
    joined_last_hour: int,
) -> DropDetailOut:
    """`now` is the DB clock (`joinOpen`); `joined_last_hour` was counted at it (B36). `view` comes from a
    read of one drop, which carries the product's content."""
    p = view.product
    if p.content is None:
        raise RuntimeError("drop detail from a list read: no product content")
    product = ProductOut(
        id=p.id,
        name=p.name,
        image=_image(view),
        image_small=p.image_small,
        image_medium=p.image_medium,
        category=p.category,
        kind=p.kind,
        items=_items(view),
        images=list(p.images),
        specs=dict(p.specs),
        condition=p.condition,
        warranty=p.warranty,
        reference_price_santim=p.reference_price_santim,
        reference_source=p.reference_source,
        retailer_reference=p.retailer_reference,
        delivery_terms=p.delivery_terms,
        **content_fields(p.content),
    )
    return DropDetailOut(
        **_summary_fields(view, registered_count, winner_handles, is_registered, now),
        product=product,
        ladder_santim=list(view.ladder),
        phases=[
            PhaseOut(from_s=ph.from_s, reset_s=ph.reset_s, kind=kind_at(view.phase_kinds, i))
            for i, ph in enumerate(view.phases)
        ],
        max_duration_s=None,
        joined_last_hour=joined_last_hour,
        registration_closes_at=view.start_at,
    )


def to_json(model: DropSummaryOut) -> dict[str, Any]:
    body: dict[str, Any] = model.model_dump(mode="json", by_alias=True)
    if body.get("isRegistered") is None:
        body.pop("isRegistered", None)
    product = body.get("product")
    if isinstance(product, dict):
        for name in ("deliveryTerms", "imageSmall", "imageMedium"):
            if name in product and product[name] is None:
                product.pop(name)
    return body
