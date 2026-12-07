"""The catalogue for admins (B29): add a product, list them. `modules/drops` owns `products`.

Products are added, never changed or removed here (plan D1): a drop's history names its product as it was
made.
The admin schema checks shapes, bounds and public text; this module checks the deployment's image hosts
(`PRODUCT_IMAGE_HOSTS`, plan D2) and writes the row. The database's CHECKs (0003, 0015, 0025, 0028) hold the
rest. B36 (0028): the prize content (`ProductContent`), the kit items' note, value and picture, and the
admin's key order of `specs` (`spec_order`, served by `ordered_specs`).
Runs inside the caller's transaction and never commits.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal, get_args
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.money import Santim
from app.modules.drops import repo
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ids import uuid7

LIST_LIMIT: Final = 500  # the newest products `GET /admin/products` answers (plan D4)
# 0015's `HTTPS_URL` (= contract `ProductImageUrl`): an https URL of plain ASCII with a host and a path, safe
# in CSS `url()` or an attribute; `tests/unit/test_admin_product_schema.py` checks the three spellings agree
IMAGE_URL_PATTERN: Final = r"^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?/[A-Za-z0-9._~%/:@!$&*+,;=?-]*$"
MAX_URL: Final = 2048
# B33 (contract 0.13.41 `ProductCategory`, `ProductKind`, `KitItem`; migration 0025's CHECKs say the same)
ProductCategory = Literal[
    "PHONE", "TV", "APPLIANCE", "AIRTIME", "OTHER", "GAMING", "BARBER", "CAFE", "JUICE", "TAILORING"
]
CATEGORIES: Final[tuple[str, ...]] = get_args(ProductCategory)
ProductKind = Literal["PRODUCT", "KIT"]
KIT_MIN_ITEMS: Final = 2
KIT_MAX_ITEMS: Final = 12
ITEM_QTY_MAX: Final = 99


# B36 (contract 0.13.45, migration 0028's CHECKs say the same)
DESCRIPTION_MAX: Final = 600
DESCRIPTION_BREAKS_MAX: Final = 3
KEY_FACTS_MAX: Final = 4
FACT_VALUE_MAX: Final = 12
FACT_LABEL_MAX: Final = 28
HIGHLIGHTS_MAX: Final = 4
HIGHLIGHT_TITLE_MAX: Final = 40
HIGHLIGHT_LINE_MAX: Final = 120
IDEAS_MAX: Final = 3
IDEA_MAX: Final = 100
NOTE_MAX: Final = 80


@dataclass(frozen=True, slots=True)
class KitItem:
    """One line of a kit (B33): `qty` 1–99 of `name` (a product name's rules, checked by the admin schema).
    B36: `note`, `value_santim` (the row's total, not a unit price) and `image_small`, each optional."""

    qty: int
    name: str
    note: str | None = None
    value_santim: int | None = None
    image_small: str | None = None


@dataclass(frozen=True, slots=True)
class KeyFact:
    """A key-fact tile (B36): `value` over `label`."""

    value: str
    label: str


@dataclass(frozen=True, slots=True)
class Highlight:
    """A product highlight (B36): a bold `title` and a `line`."""

    title: str
    line: str


@dataclass(frozen=True, slots=True)
class ProductContent:
    """B36's prize content, read with one product (the detail reads and the admin catalogue; the lists don't
    select it)."""

    description: str | None = None
    key_facts: tuple[KeyFact, ...] = ()
    highlights: tuple[Highlight, ...] = ()
    business_ideas: tuple[str, ...] = ()
    images_small: tuple[str, ...] = ()


def _jsonb(raw: object) -> Any:
    return json.loads(raw) if isinstance(raw, str) else raw


def kit_items(raw: object) -> tuple[KitItem, ...]:
    """`products.items` as stored (jsonb: a list, or its text) → the items, in order (0025's and 0028's CHECKs
    hold the shape; B36's keys are present only with a value)."""
    items = _jsonb(raw)
    if not isinstance(items, list):  # pragma: no cover - 0025's CHECK
        raise ValueError("products.items is not an array")
    return tuple(
        KitItem(
            qty=int(i["qty"]),
            name=str(i["name"]),
            note=i.get("note"),
            value_santim=None if i.get("valueSantim") is None else int(i["valueSantim"]),
            image_small=i.get("imageSmall"),
        )
        for i in items
    )


def items_json(items: tuple[KitItem, ...]) -> str:
    """The items as `products.items` stores them: B36's keys only when they hold a value (0028: a present key
    is never null), so an item without them is stored as before."""
    rows: list[dict[str, Any]] = []
    for i in items:
        row: dict[str, Any] = {"qty": i.qty, "name": i.name}
        for key, value in (("note", i.note), ("valueSantim", i.value_santim), ("imageSmall", i.image_small)):
            if value is not None:
                row[key] = value
        rows.append(row)
    return json.dumps(rows, ensure_ascii=False)


def content_of(
    description: str | None,
    key_facts: object,
    highlights: object,
    business_ideas: object,
    images_small: Sequence[str] | None,
) -> ProductContent:
    """B36's columns as stored (0028's CHECKs hold the shapes) → the content."""
    return ProductContent(
        description=description,
        key_facts=tuple(KeyFact(value=str(f["value"]), label=str(f["label"])) for f in _jsonb(key_facts)),
        highlights=tuple(Highlight(title=str(h["title"]), line=str(h["line"])) for h in _jsonb(highlights)),
        business_ideas=tuple(str(b) for b in _jsonb(business_ideas)),
        images_small=tuple(images_small or ()),
    )


def ordered_specs(raw: object, order: list[str] | None) -> dict[str, str]:
    """`specs` in the admin's order (B36 scope 10): `spec_order` when stored (0028: exactly the keys), else
    jsonb's own order (a product made before 0028, as it was served)."""
    specs = _jsonb(raw)
    if order is None:
        return {str(k): str(v) for k, v in specs.items()}
    return {k: str(specs[k]) for k in order}


@dataclass(frozen=True, slots=True)
class ProductSpec:
    """A product as an admin gives it (validated by the admin schema)."""

    name: str
    specs: Mapping[str, str]
    condition: str
    category: str
    kind: ProductKind
    items: tuple[KitItem, ...]  # B33: 2–12 for a KIT, none for a PRODUCT (the admin schema checks it)
    cost_santim: int
    reference_price_santim: int | None
    reference_source: str | None
    retailer_reference: str | None
    images: tuple[str, ...]
    image_small: str | None
    image_medium: str | None
    warranty: str | None
    delivery_terms: str | None
    stock: int
    content: ProductContent = ProductContent()  # B36 (the admin schema checks the kind-only fields)


@dataclass(frozen=True, slots=True)
class CatalogueProduct:
    """A product as admins see it (`AdminProduct`)."""

    id: uuid.UUID
    name: str
    specs: Mapping[str, str]
    condition: str
    category: str
    kind: ProductKind
    items: tuple[KitItem, ...]
    cost_santim: Santim
    reference_price_santim: Santim | None
    reference_source: str | None
    retailer_reference: str | None
    images: tuple[str, ...]
    image_small: str | None
    image_medium: str | None
    warranty: str | None
    delivery_terms: str | None
    stock: int
    created_at: datetime
    drop_count: int
    content: ProductContent  # B36


def check_image_hosts(spec: ProductSpec, allowed: frozenset[str] | None) -> None:
    """422 `VALIDATION` (`product.image_host`) for each image URL whose host isn't listed; None allows any.
    The URL's whole authority must equal an entry (security MINOR 2): a URL with a port matches no entry."""
    if allowed is None:
        return
    fields: list[tuple[list[str | int], str]] = [
        (["body", "images", i], url) for i, url in enumerate(spec.images)
    ]
    for name, url in (("imageSmall", spec.image_small), ("imageMedium", spec.image_medium)):
        if url is not None:
            fields.append((["body", name], url))
    # B36: the small list and each kit item's picture
    fields.extend((["body", "imagesSmall", i], url) for i, url in enumerate(spec.content.images_small))
    fields.extend(
        (["body", "items", i, "imageSmall"], item.image_small)
        for i, item in enumerate(spec.items)
        if item.image_small is not None
    )
    errors = [
        {"loc": loc, "msg": "this image host isn't allowed here", "type": "product.image_host"}
        for loc, url in fields
        if urlsplit(url).netloc.lower() not in allowed  # exact: a port or userinfo never matches
    ]
    if errors:
        raise ProblemError(
            ErrorCode.VALIDATION, 422, "an image is on a host this deployment doesn't allow", errors=errors
        )


def _product(row: Any) -> CatalogueProduct:
    return CatalogueProduct(
        id=row.id,
        name=row.name,
        specs=ordered_specs(row.specs, row.spec_order),
        condition=row.condition,
        category=row.category,
        kind=row.kind,
        items=kit_items(row.items),
        cost_santim=Santim(int(row.cost_santim)),
        reference_price_santim=None
        if row.reference_price_santim is None
        else Santim(int(row.reference_price_santim)),
        reference_source=row.reference_source,
        retailer_reference=row.retailer_reference,
        images=tuple(row.images),
        image_small=row.image_small,
        image_medium=row.image_medium,
        warranty=row.warranty,
        delivery_terms=row.delivery_terms,
        stock=int(row.stock),
        created_at=row.created_at,
        drop_count=int(row.drop_count),
        content=content_of(
            row.description, row.key_facts, row.highlights, row.business_ideas, row.images_small
        ),
    )


async def create_product(
    conn: AsyncConnection, spec: ProductSpec, allowed_hosts: frozenset[str] | None
) -> CatalogueProduct:
    """Check the image hosts, insert the product, read it back."""
    check_image_hosts(spec, allowed_hosts)
    product_id = uuid7()
    await repo.insert_product(
        conn,
        {
            "id": product_id,
            "name": spec.name,
            "specs": json.dumps(dict(spec.specs), ensure_ascii=False),
            "condition": spec.condition,
            "category": spec.category,
            "kind": spec.kind,
            "items": items_json(spec.items),
            "cost": spec.cost_santim,
            "reference_price": spec.reference_price_santim,
            "reference_source": spec.reference_source,
            "retailer_reference": spec.retailer_reference,
            "images": list(spec.images),
            "image_small": spec.image_small,
            "image_medium": spec.image_medium,
            "warranty": spec.warranty,
            "delivery_terms": spec.delivery_terms,
            "stock": spec.stock,
            # B36: the content, and the admin's key order (scope 10: jsonb keeps none)
            "spec_order": list(spec.specs),
            "description": spec.content.description,
            "key_facts": json.dumps(
                [{"value": f.value, "label": f.label} for f in spec.content.key_facts], ensure_ascii=False
            ),
            "highlights": json.dumps(
                [{"title": h.title, "line": h.line} for h in spec.content.highlights], ensure_ascii=False
            ),
            "business_ideas": json.dumps(list(spec.content.business_ideas), ensure_ascii=False),
            "images_small": list(spec.content.images_small),
        },
    )
    row = await repo.get_product(conn, product_id)
    if row is None:  # pragma: no cover - inserted above in this transaction
        raise RuntimeError("product vanished")
    return _product(row)


async def specs_in_admin_order(conn: AsyncConnection, product: Any) -> Any:
    """A stored answer's product (an `AdminProduct`, a `DropDetail.product`) with `specs` in the admin's order
    again (B36 contract-keeper MINOR 2): an idempotency key keeps its answer as jsonb, which keeps no key
    order. The order is the product's `spec_order`, the one the first answer used (products are add-only);
    NULL (made before 0028) leaves jsonb's order, as that product was always served. Anything else is
    returned as it is."""
    if not isinstance(product, dict) or not isinstance(product.get("specs"), dict):
        return product
    try:
        product_id = uuid.UUID(str(product["id"]))
    except (KeyError, ValueError):
        return product
    order = await repo.spec_order(conn, product_id)
    specs = product["specs"]
    if order is None or sorted(order) != sorted(specs):
        return product
    return {**product, "specs": {k: specs[k] for k in order}}


async def list_products(conn: AsyncConnection) -> list[CatalogueProduct]:
    """The `LIST_LIMIT` newest products, newest first."""
    return [_product(r) for r in await repo.list_products(conn, LIST_LIMIT)]
