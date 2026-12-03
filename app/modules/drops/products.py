"""The catalogue for admins (B29): add a product, list them. `modules/drops` owns `products`.

Products are added, never changed or removed here (plan D1): a drop's history names its product as it was
made.
The admin schema checks shapes, bounds and public text; this module checks the deployment's image hosts
(`PRODUCT_IMAGE_HOSTS`, plan D2) and writes the row. The database's CHECKs (0003, 0015) hold the rest.
Runs inside the caller's transaction and never commits.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final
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


@dataclass(frozen=True, slots=True)
class ProductSpec:
    """A product as an admin gives it (validated by the admin schema)."""

    name: str
    specs: Mapping[str, str]
    condition: str
    category: str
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


@dataclass(frozen=True, slots=True)
class CatalogueProduct:
    """A product as admins see it (`AdminProduct`)."""

    id: uuid.UUID
    name: str
    specs: Mapping[str, str]
    condition: str
    category: str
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
    specs = json.loads(row.specs) if isinstance(row.specs, str) else row.specs
    return CatalogueProduct(
        id=row.id,
        name=row.name,
        specs={str(k): str(v) for k, v in specs.items()},
        condition=row.condition,
        category=row.category,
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
        },
    )
    row = await repo.get_product(conn, product_id)
    if row is None:  # pragma: no cover - inserted above in this transaction
        raise RuntimeError("product vanished")
    return _product(row)


async def list_products(conn: AsyncConnection) -> list[CatalogueProduct]:
    """The `LIST_LIMIT` newest products, newest first."""
    return [_product(r) for r in await repo.list_products(conn, LIST_LIMIT)]
