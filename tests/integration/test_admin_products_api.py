"""B29 admin products: create (roles, idempotency, validation before the database, the image-host allowlist,
the audit row), list, and a drop made and published from a product the route added. B33: a business kit
(criterion 2: `kind`, `items`, the audit line's kind and item count, the 422s)."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.shared.db import snapshot
from tests._api import ApiRig, start_api, stop_api
from tests._db import DbUrls
from tests._keys import KeySet
from tools.admin_token import DEV_ADMIN_ID

pytestmark = pytest.mark.slow

IMG = "https://cdn.example.et/p/a17.webp"
PATH = "/v1/admin/products"


def _body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": "Galaxy A17 128 GB",
        "specs": {"Storage": "128 GB", "Colour": "Black"},
        "condition": "NEW",
        "category": "PHONE",
        "costSantim": 3_300_000,
        "referencePriceSantim": 3_500_000,
        "referenceSource": "Avg of 3 Addis retailers, 12 Nov",
        "images": [IMG, "https://cdn.example.et/p/a17-back.webp"],
        "imageSmall": "https://cdn.example.et/p/a17-160.webp",
        "imageMedium": "https://cdn.example.et/p/a17-720.webp",
        "warranty": "1 year",
        "deliveryTerms": "Delivered in Addis Ababa within 3 days",
        "stock": 2,
    }
    body.update(overrides)
    return body


async def _create(api: ApiRig, body: dict[str, Any], key: uuid.UUID | None = None, role: str = "OPS") -> Any:
    return await api.client.post(PATH, json=body, headers=api.admin_headers(role, key))


async def _counts(api: ApiRig) -> tuple[int, int, int]:
    async with snapshot(api.engine) as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT (SELECT count(*) FROM products), (SELECT count(*) FROM audit_log), "
                    "(SELECT count(*) FROM admin_idempotency_keys)"
                )
            )
        ).one()
    return int(row[0]), int(row[1]), int(row[2])


async def test_create_201_audited_and_listed(api: ApiRig) -> None:
    resp = await _create(api, _body())
    assert resp.status_code == 201, resp.text
    product = resp.json()
    expected = _body()
    assert {k: product[k] for k in expected} == expected
    assert product["retailerReference"] is None and product["dropCount"] == 0
    assert product["createdAt"].endswith("Z") and len(product["createdAt"]) == 24  # ms + Z
    async with snapshot(api.engine) as conn:
        row = (
            await conn.execute(
                text("SELECT name, cost_santim, reference_evidence, images FROM products WHERE id = :id"),
                {"id": product["id"]},
            )
        ).one()
        audit = (
            await conn.execute(
                text("SELECT actor_type, actor_id, action, entity, entity_id, data FROM audit_log")
            )
        ).all()
    assert (row.name, row.cost_santim, list(row.images)) == (
        "Galaxy A17 128 GB",
        3_300_000,
        _body()["images"],
    )
    assert (
        json.loads(row.reference_evidence)
        if isinstance(row.reference_evidence, str)
        else row.reference_evidence
    ) == {}
    assert len(audit) == 1
    actor_type, actor_id, action, entity, entity_id, data = audit[0]
    assert (actor_type, actor_id, action, entity, str(entity_id)) == (
        "ADMIN", DEV_ADMIN_ID, "product.created", "product", product["id"]
    )  # fmt: skip
    data = json.loads(data) if isinstance(data, str) else data
    assert data == {
        "category": "PHONE",
        "kind": "PRODUCT",
        "condition": "NEW",
        "costSantim": 3_300_000,
        "referencePriceSantim": 3_500_000,
        "stock": 2,
        "imageCount": 2,
        "itemCount": 0,
        "keyFactCount": 0,
        "highlightCount": 0,
        "businessIdeaCount": 0,
        "valuedItemCount": 0,
        "smallImageCount": 0,
    }  # fmt: skip  -- no name, no text (plan §1; B33: the kind and the item count, never an item's name)
    assert (product["kind"], product["items"]) == ("PRODUCT", [])
    listed = await api.client.get(PATH, headers=api.admin_headers("FINANCE"))
    assert listed.status_code == 200 and listed.json() == [product]


async def test_replay_and_key_reuse(api: ApiRig) -> None:
    key = uuid.uuid4()
    first = await _create(api, _body(), key)
    assert first.status_code == 201
    again = await _create(api, _body(), key)
    assert (again.status_code, again.json()) == (201, first.json())
    before = await _counts(api)
    reused = await _create(api, _body(name="Galaxy A18"), key)
    assert (reused.status_code, reused.json()["code"]) == (422, "VALIDATION")
    assert await _counts(api) == before == (1, 1, 1)
    # the key is the admin's: another admin's same key is a new request
    other = await api.client.post(PATH, json=_body(), headers=api.admin_headers("OPS", key, sub=uuid.uuid4()))
    assert other.status_code == 201 and other.json()["id"] != first.json()["id"]


@pytest.mark.parametrize("role", ["ADMIN", "OPS"])
async def test_roles_that_create(api: ApiRig, role: str) -> None:
    assert (await _create(api, _body(), role=role)).status_code == 201


@pytest.mark.parametrize("role", ["FINANCE", "COMPLIANCE", "SUPPORT"])
async def test_roles_that_may_not_create(api: ApiRig, role: str) -> None:
    resp = await _create(api, _body(), role=role)
    assert (resp.status_code, resp.json()["code"]) == (403, "FORBIDDEN")
    assert await _counts(api) == (0, 0, 0)


async def test_no_token_and_a_user_token(api: ApiRig) -> None:
    for method in ("GET", "POST"):
        resp = await api.client.request(
            method, PATH, json=_body(), headers={"Idempotency-Key": str(uuid.uuid4())}
        )
        assert (resp.status_code, resp.json()["code"]) == (401, "UNAUTHENTICATED")
    session = await api.login()
    user = {"Authorization": f"Bearer {session['accessToken']}", "Idempotency-Key": str(uuid.uuid4())}
    assert (await api.client.post(PATH, json=_body(), headers=user)).status_code == 401
    assert (await api.client.get(PATH, headers=user)).status_code == 401
    assert await _counts(api) == (0, 0, 0)


async def test_list_roles(api: ApiRig) -> None:
    for role in ("ADMIN", "OPS", "FINANCE", "COMPLIANCE"):
        assert (await api.client.get(PATH, headers=api.admin_headers(role))).status_code == 200
    resp = await api.client.get(PATH, headers=api.admin_headers("SUPPORT"))
    assert (resp.status_code, resp.json()["code"]) == (403, "FORBIDDEN")


async def test_missing_key(api: ApiRig) -> None:
    headers = api.admin_headers("OPS")
    del headers["Idempotency-Key"]
    resp = await api.client.post(PATH, json=_body(), headers=headers)
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")
    assert await _counts(api) == (0, 0, 0)


@pytest.mark.parametrize(
    "overrides",
    [
        {"images": ["http://cdn.example.et/p.webp"]},  # 0003 would take http: the API refuses first
        {"images": []},  # 0003 takes an empty array
        {"specs": {"k": 1}},  # 0003's flat-strings CHECK
        {"condition": "BROKEN"},  # 0003's condition CHECK
        {"category": "CAR"},  # 0015's category CHECK
        {"costSantim": -1},  # 0001's cost CHECK
        {"imageSmall": "https://cdn.example.et/a b.webp"},  # 0015's https CHECK
        {"warranty": ""},  # 0003's length CHECK
        {"name": "x" * 121},  # no CHECK in the database: the API's bound
        {"name": "Call 0911 223 344"},
        {"stock": -1},
        {"referenceEvidence": {}},
        # B33 (criterion 2c): 0025's CHECKs would refuse these too; the API refuses first
        {"kind": "KIT", "items": [{"qty": 2, "name": "PS5 console"}]},
        {"items": [{"qty": 2, "name": "PS5 console"}, {"qty": 1, "name": "TV"}]},  # a PRODUCT with items
        {"kind": "KIT", "items": [{"qty": 100, "name": "TV"}, {"qty": 1, "name": "PS5"}]},
        {"kind": "KIT", "items": [{"qty": 1, "name": "TV", "x": 1}, {"qty": 1, "name": "PS5"}]},
        {"kind": "KIT", "items": [{"qty": 1, "name": "Call 0911 223 344"}, {"qty": 1, "name": "PS5"}]},
        {"category": "gaming"},
    ],
)
async def test_invalid_bodies_store_nothing(api: ApiRig, overrides: dict[str, Any]) -> None:
    resp = await _create(api, _body(**overrides))
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), resp.text
    assert await _counts(api) == (0, 0, 0)


@pytest.fixture
async def allowlisted(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    rig, lifespan = await start_api(
        app_engine, telebirr_keys, clean_db, redis_url, product_image_hosts="cdn.example.et"
    )
    try:
        yield rig
    finally:
        await stop_api(rig, lifespan)


async def test_image_host_allowlist(allowlisted: ApiRig) -> None:
    api = allowlisted
    resp = await _create(api, _body(imageMedium="https://elsewhere.example/m.webp"))
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")
    assert resp.json()["errors"] == [
        {
            "loc": ["body", "imageMedium"],
            "msg": "this image host isn't allowed here",
            "type": "product.image_host",
        }
    ]
    assert await _counts(api) == (0, 0, 0)  # nothing stored: the same key may be retried with a fixed body
    assert (await _create(api, _body())).status_code == 201


async def test_list_newest_first_with_drop_count(api: ApiRig) -> None:
    first = (await _create(api, _body(name="First"))).json()
    await _create(api, _body(name="Second", stock=0, referencePriceSantim=None))
    await api.client.post(
        "/v1/admin/drops", json=await api.drop_body(uuid.UUID(first["id"])), headers=api.admin_headers()
    )
    listed = (await api.client.get(PATH, headers=api.admin_headers())).json()
    assert [p["name"] for p in listed] == ["Second", "First"]
    assert [p["dropCount"] for p in listed] == [0, 1]
    assert listed[0]["stock"] == 0 and listed[0]["referencePriceSantim"] is None
    assert listed[1]["costSantim"] == 3_300_000


async def test_product_from_the_route_makes_a_drop(api: ApiRig) -> None:
    """Criterion 6: the product the route added is a drop's product, published and public."""
    product = (await _create(api, _body(deliveryTerms=None))).json()
    created = await api.client.post(
        "/v1/admin/drops", json=await api.drop_body(uuid.UUID(product["id"])), headers=api.admin_headers()
    )
    assert created.status_code == 201, created.text
    drop_id = created.json()["id"]
    await api.publish(drop_id)
    public = (await api.client.get(f"/v1/drops/{drop_id}")).json()["product"]
    assert (public["id"], public["name"], public["image"]) == (product["id"], "Galaxy A17 128 GB", IMG)
    assert public["specs"] == {"Storage": "128 GB", "Colour": "Black"} and public["category"] == "PHONE"
    assert public["imageSmall"] == _body()["imageSmall"] and "deliveryTerms" not in public
    assert "costSantim" not in public and "stock" not in public  # admin only


# ------------------------------------------------------------------ B33: business kits
GAME_ZONE = [
    {"qty": 2, "name": "55-inch TV"},
    {"qty": 2, "name": "PS5 console"},
    {"qty": 4, "name": "Controller"},
]
# B36 (0.13.45): every `KitItem` is served with its note, value and picture, null when absent
SERVED_ZONE = [{**i, "note": None, "valueSantim": None, "imageSmall": None} for i in GAME_ZONE]


def _kit(**overrides: Any) -> dict[str, Any]:
    kit: dict[str, Any] = {
        "name": "Game zone kit",
        "specs": {},
        "category": "GAMING",
        "kind": "KIT",
        "items": GAME_ZONE,
        "costSantim": 9_000_000,
        "referencePriceSantim": 12_000_000,
    }
    return _body(**(kit | overrides))


async def test_create_kit(api: ApiRig) -> None:
    """Criterion 2: a kit is stored and answered with its kind and items, in order; the audit line counts the
    items and names none of them; a replay answers the same kit."""
    key = uuid.uuid4()
    resp = await _create(api, _kit(), key)
    assert resp.status_code == 201, resp.text
    kit = resp.json()
    assert (kit["kind"], kit["items"], kit["category"]) == ("KIT", SERVED_ZONE, "GAMING")
    assert kit["referencePriceSantim"] == 12_000_000  # the whole kit's value
    assert (await _create(api, _kit(), key)).json() == kit
    async with snapshot(api.engine) as conn:
        row = (
            await conn.execute(text("SELECT kind, items FROM products WHERE id = :id"), {"id": kit["id"]})
        ).one()
        (data,) = (await conn.execute(text("SELECT data FROM audit_log"))).one()
    assert (
        row.kind == "KIT"
        and (json.loads(row.items) if isinstance(row.items, str) else row.items) == GAME_ZONE
    )
    data = json.loads(data) if isinstance(data, str) else data
    assert (data["kind"], data["itemCount"], data["category"]) == ("KIT", 3, "GAMING")
    assert not any(str(i["name"]) in json.dumps(data) for i in GAME_ZONE)  # no text in the permanent log
    listed = (await api.client.get(PATH, headers=api.admin_headers())).json()
    assert listed == [kit]


async def test_kit_422s_name_the_items(api: ApiRig) -> None:
    for body in (_kit(items=GAME_ZONE[:1]), _body(items=GAME_ZONE)):
        resp = await _create(api, body)
        assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), resp.text
        assert [e["loc"] for e in resp.json()["errors"]] == [["body", "items"]]
    assert await _counts(api) == (0, 0, 0)


async def test_a_kit_makes_a_drop(api: ApiRig) -> None:
    """Admin drop create is unchanged: a kit's drop is made, published and read as any drop."""
    kit = (await _create(api, _kit())).json()
    created = await api.client.post(
        "/v1/admin/drops", json=await api.drop_body(uuid.UUID(kit["id"])), headers=api.admin_headers()
    )
    assert created.status_code == 201, created.text
    assert (created.json()["product"]["kind"], created.json()["product"]["items"]) == ("KIT", SERVED_ZONE)
    await api.publish(created.json()["id"])
    public = (await api.client.get(f"/v1/drops/{created.json()['id']}")).json()
    assert (public["product"]["kind"], public["product"]["items"]) == ("KIT", SERVED_ZONE)


async def test_a_replay_stored_before_b33_answers_as_0_13_41(api: ApiRig) -> None:
    """Contract-keeper MINOR 1: a key stored by 0.13.40 (its body has no `kind` / `items`, its hash leaves the
    defaults out) replays after the deploy as a 0.13.41 `AdminProduct` of a PRODUCT, never creating twice."""
    from app.modules.admin.products_router import hashed_body
    from app.modules.admin.schemas import AdminProductCreateIn
    from app.shared.db import tx
    from app.shared.idempotency import request_hash, store

    key = uuid.uuid4()
    first = (await _create(api, _body(), key)).json()
    old_body = {k: v for k, v in first.items() if k not in ("kind", "items")}  # as 0.13.40 stored it
    req_hash = request_hash(
        "POST", "/admin/products", hashed_body(AdminProductCreateIn.model_validate(_body()))
    )
    other_key = uuid.uuid4()
    async with tx(api.engine) as conn:
        await store(conn, DEV_ADMIN_ID, str(other_key), req_hash, 201, old_body, scope="admin")
    before = await _counts(api)
    again = await _create(api, _body(), other_key)
    assert (again.status_code, again.json()) == (201, first)  # kind PRODUCT, items []
    assert (await _counts(api))[0] == before[0]  # no second product
