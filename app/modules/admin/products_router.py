"""`/v1/admin/products` (B29): add a catalogue product, list the catalogue.

Included by `router.py` (so `app/entrypoints/api.py`, a perf path, is unchanged): the admin surface only, as
every `/v1/admin/*` route (ADR-017; a public process answers 404 before routing).

| Route | Roles |
|---|---|
| create | ADMIN, OPS |
| list | ADMIN, OPS, FINANCE, COMPLIANCE |

Create: one transaction, key lock (`lock_key_nowait`: a same-key request while one runs answers 503 at once) →
replay → the image hosts (`PRODUCT_IMAGE_HOSTS`; B36: the small images and the items' pictures too) →
insert → store → audit row **last** (`product.created`: ids, enums (B33: the kind too), santim and counts
(B33: the kit's items too; B36: key facts, highlights, business ideas, valued items, small images); no text,
not even the name or an item's: the log is permanent). No drop row, no clock
deadline, no money. Products are never changed or removed here (plan D1).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.modules.admin.schemas import AdminProductCreateIn, AdminProductOut, product_out
from app.modules.audit.interface import write as audit_write
from app.modules.auth.interface import AdminPrincipal, AdminRole, require_admin_roles
from app.modules.drops.interface import CatalogueProduct, create_product, list_products, specs_in_admin_order
from app.shared.config import settings_of
from app.shared.db import engine_of, snapshot, tx
from app.shared.idempotency import IdempotencyKey, lock_key_nowait, replay, request_hash, store
from app.shared.json_body import JsonRoute

router = APIRouter(tags=["admin"], route_class=JsonRoute)  # `router.py` adds the `/admin` prefix

CatalogueAdmin = Annotated[AdminPrincipal, Depends(require_admin_roles(AdminRole.ADMIN, AdminRole.OPS))]
CatalogueViewer = Annotated[
    AdminPrincipal,
    Depends(require_admin_roles(AdminRole.ADMIN, AdminRole.OPS, AdminRole.FINANCE, AdminRole.COMPLIANCE)),
]


def _created_audit(product: CatalogueProduct) -> dict[str, Any]:
    """Enums, santim and counts only: no free text (`audit.write` refuses what its redaction would change)."""
    return {
        "category": product.category,
        "kind": product.kind,  # B33
        "condition": product.condition,
        "costSantim": int(product.cost_santim),
        "referencePriceSantim": None
        if product.reference_price_santim is None
        else int(product.reference_price_santim),
        "stock": product.stock,
        "imageCount": len(product.images),
        "itemCount": len(product.items),  # B33: a kit's items, counted (never their names)
        # B36: the prize content, counted (never its text)
        "keyFactCount": len(product.content.key_facts),
        "highlightCount": len(product.content.highlights),
        "businessIdeaCount": len(product.content.business_ideas),
        "valuedItemCount": sum(1 for i in product.items if i.value_santim is not None),
        "smallImageCount": len(product.content.images_small),
    }


# B36: the content members and their defaults, left out of the hash while at them
_CONTENT_DEFAULTS: dict[str, Any] = {
    "imagesSmall": [],
    "description": None,
    "keyFacts": [],
    "highlights": [],
    "businessIdeas": [],
}
_ITEM_DEFAULTS: tuple[str, ...] = ("note", "valueSantim", "imageSmall")


def hashed_body(body: AdminProductCreateIn) -> dict[str, Any]:
    """The body as the key's hash reads it. B33: a PRODUCT's `kind` and empty `items` (the defaults) are left
    out, so a product body hashes as it did before 0.13.41 and a retry across the deploy still replays. B36:
    so are the content members at their defaults and an item's null note, value and picture (plan D7)."""
    data = body.model_dump(mode="json", by_alias=True)
    for name, default in _CONTENT_DEFAULTS.items():
        if data[name] == default:
            del data[name]
    data["items"] = [
        {k: v for k, v in item.items() if not (k in _ITEM_DEFAULTS and v is None)} for item in data["items"]
    ]
    if data["kind"] == "PRODUCT" and not data["items"]:
        del data["kind"], data["items"]
    return data


def stored_answer(body: Any) -> Any:
    """A replay's body (B33 contract-keeper MINOR 1): one stored by 0.13.40 has no `kind` / `items`; its hash
    matched a PRODUCT's (`hashed_body`), so it is answered as 0.13.41's `AdminProduct` of a PRODUCT. B36: one
    stored before 0.13.45 gains the content members empty and each item's null note, value and picture (its
    hash matched a body without content), so it reads as 0.13.45's `AdminProduct`."""
    if not isinstance(body, dict):
        return body
    if "kind" not in body:
        body = {**body, "kind": "PRODUCT", "items": []}
    if "keyFacts" not in body:
        body = {**_CONTENT_DEFAULTS, **body}
        items = body.get("items")
        if isinstance(items, list):
            body["items"] = [
                {**dict.fromkeys(_ITEM_DEFAULTS), **i} if isinstance(i, dict) else i for i in items
            ]
    return body


@router.post("/products", status_code=201, response_model=AdminProductOut)
async def create(
    request: Request, body: AdminProductCreateIn, key: IdempotencyKey, admin: CatalogueAdmin
) -> JSONResponse:
    req_hash = request_hash("POST", "/admin/products", hashed_body(body))
    hosts = settings_of(request).image_host_allowlist
    async with tx(engine_of(request)) as conn:
        await lock_key_nowait(conn, admin.admin_id, key, scope="admin")
        stored = await replay(conn, admin.admin_id, key, req_hash, scope="admin")
        if stored is not None:  # B36: `specs` in the admin's order again (jsonb kept none)
            answer = await specs_in_admin_order(conn, stored_answer(stored.body))
            return JSONResponse(answer, status_code=stored.status_code)
        product = await create_product(conn, body.spec(), hosts)
        out = product_out(product)
        await store(conn, admin.admin_id, key, req_hash, 201, out, scope="admin")
        await audit_write(
            conn,
            actor_type="ADMIN",
            actor_id=admin.admin_id,
            action="product.created",
            entity="product",
            entity_id=product.id,
            data=_created_audit(product),
        )
    return JSONResponse(out, status_code=201)


@router.get("/products", response_model=list[AdminProductOut])
async def list_catalogue(request: Request, admin: CatalogueViewer) -> JSONResponse:
    async with snapshot(engine_of(request)) as conn:
        products = await list_products(conn)
    return JSONResponse([product_out(p) for p in products])
