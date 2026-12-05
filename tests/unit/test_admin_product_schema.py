"""B29 criterion 2 and D2: `AdminProductCreate` accepts and refuses as the contract says, the image-host
allowlist (`PRODUCT_IMAGE_HOSTS`) and its settings. B33 (criterion 2c): kits, their items and the new
categories. Pure: no database."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any, get_args

import pytest
import yaml
from pydantic import ValidationError

from app.modules.admin.schemas import AdminProductCreateIn
from app.modules.drops.interface import IMAGE_URL_PATTERN, MAX_URL
from app.modules.drops.products import CATEGORIES, KIT_MAX_ITEMS, KitItem, ProductSpec, check_image_hosts
from app.modules.drops.service import KindFilter
from app.shared.config import Settings
from app.shared.errors import ProblemError

CONTRACT = yaml.safe_load((Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text())
SCHEMAS = CONTRACT["components"]["schemas"]
IMG = "https://cdn.example.et/p/a17.webp"


def _body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": "Galaxy A17 128 GB",
        "condition": "NEW",
        "category": "PHONE",
        "costSantim": 3_300_000,
        "images": [IMG],
    }
    body.update(overrides)
    return {k: v for k, v in body.items() if v is not ...}


def _parse(**overrides: Any) -> AdminProductCreateIn:
    return AdminProductCreateIn.model_validate(_body(**overrides))


def _refused(**overrides: Any) -> None:
    with pytest.raises(ValidationError):
        _parse(**overrides)


def test_the_minimal_body_and_its_defaults() -> None:
    spec = _parse().spec()
    assert spec.specs == {} and spec.stock == 1 and spec.images == (IMG,)
    assert spec.reference_price_santim is None and spec.delivery_terms is None and spec.image_small is None
    assert (spec.kind, spec.items) == ("PRODUCT", ())  # B33: a product unless it says KIT


# ------------------------------------------------------------------ B33: kits
GAME_ZONE = [
    {"qty": 2, "name": "55-inch TV"},
    {"qty": 2, "name": "PS5 console"},
    {"qty": 4, "name": "Controller"},
]


def test_a_kit_and_its_items_in_order() -> None:
    spec = _parse(kind="KIT", category="GAMING", items=GAME_ZONE).spec()
    assert spec.kind == "KIT" and spec.category == "GAMING"
    assert spec.items == (KitItem(2, "55-inch TV"), KitItem(2, "PS5 console"), KitItem(4, "Controller"))


@pytest.mark.parametrize(
    "name",
    [
        "55-inch TV",
        "Wi-Fi 6 router",
        "2.5L kettle",
        "Firmware v1.2",
        "No.1 clippers",
        "ፕሌይስቴሽን 5",
        "Café chair",
        "e\u0301",
    ],
)
def test_names_that_still_pass(name: str) -> None:
    """The B33 link and blank rules keep real names (a decimal, a version, a dash, Ge'ez, one combining
    mark)."""
    assert (
        _parse(name=name, kind="KIT", items=[{"qty": 1, "name": name}, GAME_ZONE[1]]).spec().items[0].name
        == name
    )


def test_kit_bounds_that_pass() -> None:
    two = [{"qty": 1, "name": "Chair"}, {"qty": 99, "name": "Chair"}]  # names may repeat; qty 1 and 99
    assert len(_parse(kind="KIT", items=two).spec().items) == 2
    twelve = [{"qty": 1, "name": f"Item {chr(65 + i)}"} for i in range(12)]
    assert len(_parse(kind="KIT", items=twelve).spec().items) == 12
    assert _parse(kind="KIT", items=[{"qty": 1, "name": "x" * 120}, GAME_ZONE[0]]).spec().items[0].name


@pytest.mark.parametrize(
    "overrides",
    [
        {"kind": "KIT"},  # no items
        {"kind": "KIT", "items": GAME_ZONE[:1]},  # one item
        {"kind": "KIT", "items": [{"qty": 1, "name": f"Item {chr(65 + i)}"} for i in range(13)]},
        {"items": GAME_ZONE},  # a PRODUCT (the default) with items
        {"kind": "PRODUCT", "items": GAME_ZONE[:2]},
        {"kind": "kit", "items": GAME_ZONE},  # the enum is upper case
        {"kind": "BUNDLE", "items": GAME_ZONE},
        {"kind": None, "items": GAME_ZONE},
        {"kind": "KIT", "items": None},
        {"kind": "KIT", "items": [{"qty": 0, "name": "TV"}, GAME_ZONE[1]]},
        {"kind": "KIT", "items": [{"qty": 100, "name": "TV"}, GAME_ZONE[1]]},
        {"kind": "KIT", "items": [{"qty": 1.5, "name": "TV"}, GAME_ZONE[1]]},
        {"kind": "KIT", "items": [{"qty": "2", "name": "TV"}, GAME_ZONE[1]]},
        {"kind": "KIT", "items": [{"qty": True, "name": "TV"}, GAME_ZONE[1]]},
        {"kind": "KIT", "items": [{"name": "TV"}, GAME_ZONE[1]]},
        {"kind": "KIT", "items": [{"qty": 1}, GAME_ZONE[1]]},
        {"kind": "KIT", "items": [{"qty": 1, "name": "TV", "price": 5}, GAME_ZONE[1]]},  # exact keys
        {"kind": "KIT", "items": [{"qty": 1, "name": ""}, GAME_ZONE[1]]},
        {"kind": "KIT", "items": [{"qty": 1, "name": "x" * 121}, GAME_ZONE[1]]},
        {"kind": "KIT", "items": [{"qty": 1, "name": " TV"}, GAME_ZONE[1]]},  # blanks at an end
        {"kind": "KIT", "items": [{"qty": 1, "name": "TV\nRemote"}, GAME_ZONE[1]]},  # one line
        {"kind": "KIT", "items": [{"qty": 1, "name": "TV\u2028Remote"}, GAME_ZONE[1]]},
        {"kind": "KIT", "items": [{"qty": 1, "name": "Call 0911234567"}, GAME_ZONE[1]]},  # personal data
        {"kind": "KIT", "items": [{"qty": 1, "name": "see https://x.example"}, GAME_ZONE[1]]},  # a link
        {"kind": "KIT", "items": [{"qty": 1, "name": "TV\u0007"}, GAME_ZONE[1]]},  # a control character
        {"kind": "KIT", "items": [GAME_ZONE[0], "PS5"]},
        {"kind": "KIT", "items": {"qty": 1, "name": "TV"}},
        # security review MINOR 1: links public_text_problem let through (now on every list card)
        *(
            {"kind": "KIT", "items": [{"qty": 1, "name": name}, GAME_ZONE[1]]}
            for name in (
                "t.me/someone",
                "wa.me/251911",
                "Telegram.me/x",
                "bit.ly/abc",
                "evil.com/x",
                "drop.et",
            )
        ),
        {"kind": "KIT", "items": [{"qty": 1, "name": "javascript:alert(1)"}, GAME_ZONE[1]]},
        {"kind": "KIT", "items": [{"qty": 1, "name": "[x](javascript:alert(1))"}, GAME_ZONE[1]]},
        # security NIT 1: blank-looking or overflowing names
        *(
            {"kind": "KIT", "items": [{"qty": 1, "name": name}, GAME_ZONE[1]]}
            for name in ("\u3164", "\u115f", "\uffa0", "\u2800", "\u0301\u0301", "T" + "\u0301" * 3)
        ),
    ],
)
def test_kit_rules(overrides: dict[str, Any]) -> None:
    """Criterion 2c: a KIT needs 2–12 items, a PRODUCT none; each item exactly {qty 1–99, a product name}."""
    _refused(**overrides)


@pytest.mark.parametrize(
    ("overrides", "loc"),
    [
        ({"kind": "KIT", "items": GAME_ZONE[:1]}, ["items"]),
        ({"items": GAME_ZONE}, ["items"]),
        ({"kind": "KIT", "items": [{"qty": 0, "name": "TV"}, GAME_ZONE[1]]}, ["items", 0, "qty"]),
        (
            {"kind": "KIT", "items": [GAME_ZONE[0], {"qty": 1, "name": "Call 0911234567"}]},
            ["items", 1, "name"],
        ),
    ],
)
def test_kit_errors_name_the_field(overrides: dict[str, Any], loc: list[str | int]) -> None:
    with pytest.raises(ValidationError) as err:
        _parse(**overrides)
    assert [list(e["loc"]) for e in err.value.errors()] == [loc]


def test_a_product_hashes_as_before_b33() -> None:
    """A retry across the deploy: a PRODUCT body's key hash leaves out the new defaults, so it is the hash the
    0.13.40 server stored; a kit's keeps them (a kit and a product never share a hash)."""
    from app.modules.admin.products_router import hashed_body

    plain = hashed_body(_parse())
    assert "kind" not in plain and "items" not in plain
    assert hashed_body(_parse(kind="PRODUCT", items=[])) == plain  # sent or not, one request
    kit = hashed_body(_parse(kind="KIT", items=GAME_ZONE))
    assert (kit["kind"], kit["items"]) == ("KIT", GAME_ZONE)


@pytest.mark.parametrize("category", CATEGORIES)
def test_every_category(category: str) -> None:
    """Criterion 2c: the five B33 categories with the old ones, for products and kits alike."""
    assert _parse(category=category).spec().category == category
    assert _parse(category=category, kind="KIT", items=GAME_ZONE).spec().category == category


def test_categories_are_the_contracts_and_0025s() -> None:
    assert list(CATEGORIES) == SCHEMAS["ProductCategory"]["enum"]
    m0025 = importlib.import_module("migrations.versions.0025_product_kinds")
    assert m0025.CATEGORIES == CATEGORIES
    assert (m0025.KIT_MIN_ITEMS, m0025.KIT_MAX_ITEMS, m0025.ITEM_QTY_MAX, m0025.NAME_MAX) == (2, 12, 99, 120)
    assert m0025.KINDS == tuple(SCHEMAS["ProductKind"]["enum"]) == ("PRODUCT", "KIT")
    item = SCHEMAS["KitItem"]["properties"]
    assert (item["qty"]["minimum"], item["qty"]["maximum"]) == (1, 99)
    assert (item["name"]["minLength"], item["name"]["maxLength"]) == (1, 120)
    assert SCHEMAS["AdminProductCreate"]["properties"]["items"]["maxItems"] == 12
    # contract-keeper NIT 2: every `items` the server sends is the same bounded list of KitItem
    summary_product = SCHEMAS["DropSummary"]["properties"]["product"]["properties"]
    for items in (
        SCHEMAS["Product"]["properties"]["items"],
        summary_product["items"],
        SCHEMAS["AdminProduct"]["properties"]["items"],
        SCHEMAS["AdminProductCreate"]["properties"]["items"],
    ):
        assert (items["maxItems"], items["items"]) == (
            KIT_MAX_ITEMS,
            {"$ref": "#/components/schemas/KitItem"},
        )
    params = {p["name"]: p["schema"] for p in CONTRACT["paths"]["/drops"]["get"]["parameters"]}
    assert params["kind"]["enum"] == list(get_args(KindFilter))


def test_multi_line_texts_keep_their_lines() -> None:
    spec = _parse(
        warranty="1 year\nScreen excluded", deliveryTerms="Addis Ababa: 3 days\nElsewhere: 7 days"
    ).spec()
    assert spec.warranty is not None and "\n" in spec.warranty


def test_a_full_body() -> None:
    spec = _parse(
        specs={"Storage": "128 GB", "Display": "6.7 inch 1080 x 2340"},
        referencePriceSantim=3_500_000,
        referenceSource="Avg of 3 Addis retailers, 12 Nov",
        retailerReference="Bole Mall shop",
        images=[IMG] * 10,
        imageSmall="https://cdn.example.et/p/a17-160.webp",
        imageMedium="https://cdn.example.et:8443/p/a17-720.webp?v=2",
        warranty="1 year",
        deliveryTerms="Delivered in Addis Ababa within 3 days",
        stock=0,
        category="OTHER",
        condition="REFURBISHED",
        costSantim=0,
    ).spec()
    assert spec.stock == 0 and spec.cost_santim == 0 and len(spec.images) == 10


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": ...},
        {"name": ""},
        {"name": "x" * 121},
        {"name": " Galaxy"},
        {"name": "Galaxy "},
        {"name": "Call 0911 223 344"},  # a phone number
        {"name": "see https://shop.example"},  # a link
        {"name": "mail a@b.et"},
        {"name": "A17‮"},  # a bidi override
        {"name": "A17\nFree prize"},  # security MINOR 1: one line
        {"name": "A17\rx"},
        {"name": "A17\u2028Free prize"},  # LINE SEPARATOR
        {"specs": {"k": "a\u2029b"}},  # PARAGRAPH SEPARATOR
        {"specs": {"Storage": "128\nGB"}},
        {"specs": {"Sto\nrage": "128 GB"}},
        {"referenceSource": "a\nb"},
        {"retailerReference": "a\nb"},
        {"name": 17},
        {"condition": "BROKEN"},
        {"category": "CAR"},
        {"costSantim": ...},
        {"costSantim": -1},
        {"costSantim": 1_000_000_001},
        {"costSantim": 33.5},
        {"costSantim": "3300000"},  # strict: a string is not an integer
        {"costSantim": True},
        {"referencePriceSantim": -1},
        {"referencePriceSantim": 1_000_000_001},
        {"images": ...},
        {"images": []},
        {"images": [IMG] * 11},
        {"images": ["http://cdn.example.et/p.webp"]},  # https only
        {"images": ["https://cdn.example.et"]},  # no path
        {"images": ["https:///p.webp"]},  # no host
        {"images": ["https://cdn.example.et/p q.webp"]},  # a space
        {"images": ['https://cdn.example.et/p".webp']},  # a quote
        {"images": ["https://cdn.example.et/p.webp\n"]},
        {"images": ["https://cdn.example.et/" + "a" * MAX_URL]},
        {"images": [None]},
        {"imageSmall": "http://cdn.example.et/s.webp"},
        {"imageMedium": "javascript:alert(1)"},
        {"specs": {"k": 1}},  # flat strings only
        {"specs": {"k": {"nested": "x"}}},
        {"specs": {"": "v"}},
        {"specs": {"k": ""}},
        {"specs": {"k" * 61: "v"}},
        {"specs": {"k": "v" * 301}},
        {"specs": {f"k{i}": "v" for i in range(31)}},
        {"specs": {"Seller": "call 0911223344"}},
        {"warranty": ""},
        {"warranty": "w" * 501},
        {"deliveryTerms": "d" * 2001},
        {"deliveryTerms": "ask at www.example.et"},
        {"referenceSource": "r" * 501},
        {"retailerReference": " shop"},
        {"stock": -1},
        {"stock": 1_000_001},
        {"stock": None},
        {"price": 100},  # an unknown member
        {"cost_santim": 100},  # camelCase only
        {"reference_evidence": {}},
    ],
)
def test_refused(overrides: dict[str, Any]) -> None:
    _refused(**overrides)


def test_nullable_members_take_null() -> None:
    spec = _parse(
        referencePriceSantim=None, referenceSource=None, retailerReference=None, imageSmall=None,
        imageMedium=None, warranty=None, deliveryTerms=None,
    ).spec()  # fmt: skip
    assert spec.warranty is None and spec.image_medium is None


def test_the_image_pattern_is_the_contracts_and_0015s() -> None:
    assert SCHEMAS["ProductImageUrl"]["pattern"] == IMAGE_URL_PATTERN
    assert SCHEMAS["ProductImageUrl"]["maxLength"] == MAX_URL
    m0015 = importlib.import_module("migrations.versions.0015_drop_codes_catalogue")
    assert m0015.HTTPS_URL == IMAGE_URL_PATTERN and m0015.MAX_URL == MAX_URL


def test_the_schema_bounds_are_the_contracts() -> None:
    create = SCHEMAS["AdminProductCreate"]
    props = create["properties"]
    assert set(create["required"]) == {"name", "condition", "category", "costSantim", "images"}
    assert set(props) == {
        AdminProductCreateIn.model_fields[n].alias or n for n in AdminProductCreateIn.model_fields
    }
    assert (props["name"]["minLength"], props["name"]["maxLength"]) == (1, 120)
    assert (props["images"]["minItems"], props["images"]["maxItems"]) == (1, 10)
    assert props["specs"]["maxProperties"] == 30
    assert props["specs"]["additionalProperties"]["maxLength"] == 300
    assert props["costSantim"]["maximum"] == 1_000_000_000 and props["stock"]["default"] == 1
    assert props["specs"]["propertyNames"] == {"minLength": 1, "maxLength": 60}
    for name in ("referenceSource", "retailerReference", "warranty"):
        assert (props[name]["minLength"], props[name]["maxLength"]) == (1, 500), name
    assert (props["deliveryTerms"]["minLength"], props["deliveryTerms"]["maxLength"]) == (1, 2000)
    assert (props["stock"]["minimum"], props["stock"]["maximum"]) == (0, 1_000_000)
    ref = props["referencePriceSantim"]
    assert (ref["minimum"], ref["maximum"]) == (0, 1_000_000_000)
    assert props["condition"]["enum"] == ["NEW", "USED", "REFURBISHED"]
    assert SCHEMAS["ProductCategory"]["enum"][:5] == ["PHONE", "TV", "APPLIANCE", "AIRTIME", "OTHER"]
    assert (props["kind"]["default"], props["items"]["default"]) == ("PRODUCT", [])  # B33


# ------------------------------------------------------------------ D2: image hosts
def _spec(**overrides: Any) -> ProductSpec:
    return _parse(**overrides).spec()


def test_no_allowlist_allows_any_host() -> None:
    check_image_hosts(_spec(images=["https://anything.example/x.webp"]), None)


def test_the_allowlist_refuses_every_other_host_and_names_each_field() -> None:
    spec = _spec(
        images=[IMG, "https://evil.example/x.webp"],
        imageSmall="https://CDN.example.et/s.webp",  # hosts compare case-folded
        imageMedium="https://cdn.example.et.evil.example/m.webp",
    )
    with pytest.raises(ProblemError) as caught:
        check_image_hosts(spec, frozenset({"cdn.example.et"}))
    problem = caught.value
    assert (problem.code, problem.status) == ("VALIDATION", 422)
    errors = problem.extra["errors"]
    assert [e["loc"] for e in errors] == [["body", "images", 1], ["body", "imageMedium"]]
    assert {e["type"] for e in errors} == {"product.image_host"}
    check_image_hosts(_spec(imageSmall="https://CDN.example.et/s.webp"), frozenset({"cdn.example.et"}))
    with pytest.raises(ProblemError):  # security MINOR 2: the authority must match exactly, port included
        check_image_hosts(
            _spec(imageSmall="https://cdn.example.et:8443/s.webp"), frozenset({"cdn.example.et"})
        )


def test_image_hosts_setting_parses() -> None:
    assert Settings(_env_file=None).image_host_allowlist is None
    s = Settings(_env_file=None, product_image_hosts=" CDN.drop.et, img.drop.et ,")
    assert s.image_host_allowlist == frozenset({"cdn.drop.et", "img.drop.et"})


@pytest.mark.parametrize(
    "value", ["https://cdn.drop.et", "cdn.drop.et/x", "localhost", "*.drop.et", "a b.et"]
)
def test_image_hosts_setting_refuses_what_isnt_a_host(value: str) -> None:
    with pytest.raises(ValidationError, match="PRODUCT_IMAGE_HOSTS"):
        Settings(_env_file=None, product_image_hosts=value)


def test_image_hosts_setting_is_bounded() -> None:
    with pytest.raises(ValidationError, match="more than 20"):
        Settings(_env_file=None, product_image_hosts=",".join(f"h{i}.drop.et" for i in range(21)))


def test_production_requires_image_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests._settings import production_env

    production_env(monkeypatch)
    assert Settings(_env_file=None).image_host_allowlist == frozenset({"cdn.drop.et"})
    monkeypatch.setenv("PRODUCT_IMAGE_HOSTS", "")
    with pytest.raises(ValidationError, match="PRODUCT_IMAGE_HOSTS must list"):
        Settings(_env_file=None)


# ------------------------------------------------------------------ the runbook's Postman collection
def test_the_postman_collection_matches_the_contract_and_holds_no_secret() -> None:
    import json

    root = Path(__file__).resolve().parents[2]
    raw = (root / "docs" / "postman" / "drop-staging-admin.postman_collection.json").read_text()
    assert "eyJ" not in raw and "BEGIN" not in raw  # no token, no key
    variables = {v["key"]: v for v in json.loads(raw)["variable"]}
    assert variables["adminToken"]["value"] == "" and variables["adminToken"]["type"] == "secret"
    # B28a (security-privacy M1): the token goes to baseUrl, so its default fails closed: a host that never
    # resolves (RFC 6761), and a collection-level guard that stops every request until it is set. Never a
    # plausible onrender.com name (Render suffixes taken names: the plain one may be a stranger's service).
    assert variables["baseUrl"]["value"] == "https://set-admin-url-from-render.invalid"
    assert "localhost" not in raw and "http://" not in raw and "drop-staging-admin.onrender.com" not in raw
    (guard,) = json.loads(raw)["event"]
    script = "\n".join(guard["script"]["exec"])
    assert guard["listen"] == "prerequest" and "throw new Error" in script and ".invalid" in script
    items = {i["name"]: i["request"] for i in json.loads(raw)["item"]}
    product = json.loads(items["1. Add a product"]["body"]["raw"])
    product["images"] = [IMG]  # the example's placeholder host
    AdminProductCreateIn.model_validate(product)
    kit = json.loads(items["1b. Add a business kit (instead of 1)"]["body"]["raw"])  # B33
    kit["images"] = [IMG]
    assert AdminProductCreateIn.model_validate(kit).kind == "KIT"
    drop = json.loads(items["2. Create a drop (DRAFT)"]["body"]["raw"])
    assert set(drop) == set(SCHEMAS["AdminDropCreate"]["properties"])
    assert {h["key"] for h in items["2. Create a drop (DRAFT)"]["header"]} >= {"Idempotency-Key"}
