"""B36 (contract 0.13.45): `AdminProductCreate`'s prize content accepts and refuses as the contract says
(lengths, counts, line breaks, text rules, kind-only fields, the kit items' all-or-none values and their sum,
`imagesSmall`), the image hosts of the new pictures, the key hash across the deploy, the stored answer from
before it, the specs' key order, and the code's bounds against the contract's and migration 0028's. Pure: no
database."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from app.modules.admin.products_router import hashed_body, stored_answer
from app.modules.admin.router import stored_drop_answer
from app.modules.admin.schemas import AdminProductCreateIn
from app.modules.drops import products as p
from app.modules.drops.products import (
    Highlight,
    KeyFact,
    KitItem,
    ProductContent,
    check_image_hosts,
    content_of,
    items_json,
    kit_items,
    ordered_specs,
)
from app.shared.errors import ProblemError
from app.shared.idempotency import request_hash

CONTRACT = yaml.safe_load((Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text())
SCHEMAS = CONTRACT["components"]["schemas"]
IMG = "https://cdn.example.et/p/tv.webp"
IMG2 = "https://cdn.example.et/p/tv-2.webp"
SMALL = "https://cdn.example.et/p/tv-160.webp"
SMALL2 = "https://cdn.example.et/p/tv-2-160.webp"
FACTS = [
    {"value": '55"', "label": "Screen"},
    {"value": "4K", "label": "HDR picture"},
    {"value": "Smart", "label": "webOS · Wi-Fi"},
    {"value": "3 HDMI", "label": "+ 2 USB"},
]
HIGHLIGHTS = [
    {"title": "4K picture", "line": "four times the detail of Full HD, with HDR for brighter colours."},
    {"title": "Smart TV", "line": "Apps and streaming built in."},
]
GAME_ZONE = [
    {"qty": 2, "name": '43" Smart TV', "note": "Wall mount included", "valueSantim": 7_600_000},
    {"qty": 2, "name": "PlayStation 5", "note": "Disc edition, 1 TB", "valueSantim": 13_600_000},
    {"qty": 4, "name": "DualSense controller", "valueSantim": 1_800_000, "imageSmall": SMALL},
]
IDEAS = [
    "Open a game zone with 2 playing stations.",
    "Charge per hour or per match.",
    "Everything arrives together, in one delivery.",
]


def _body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": 'LG 55" 4K Smart TV',
        "condition": "NEW",
        "category": "TV",
        "costSantim": 7_000_000,
        "referencePriceSantim": 8_500_000,
        "images": [IMG, IMG2],
    }
    body.update(overrides)
    return {k: v for k, v in body.items() if v is not ...}


def _kit(**overrides: Any) -> dict[str, Any]:
    return _body(
        **{
            "name": "Game zone kit",
            "category": "GAMING",
            "kind": "KIT",
            "items": GAME_ZONE,
            "referencePriceSantim": 23_000_000,
            **overrides,
        }
    )


def _parse(body: dict[str, Any]) -> AdminProductCreateIn:
    return AdminProductCreateIn.model_validate(body)


def _locs(body: dict[str, Any]) -> list[list[str | int]]:
    with pytest.raises(ValidationError) as err:
        _parse(body)
    return [list(e["loc"]) for e in err.value.errors()]


# ------------------------------------------------------------------ accepted
def test_a_product_with_every_field() -> None:
    spec = _parse(
        _body(
            description="A 55 inch TV.\nSealed box.\n\nFree delivery in Addis.",  # 3 breaks: the most
            keyFacts=FACTS,
            highlights=HIGHLIGHTS + HIGHLIGHTS,  # 4: the most
            imagesSmall=[SMALL, SMALL2],
            imageSmall=SMALL,
        )
    ).spec()
    assert spec.content == ProductContent(
        description="A 55 inch TV.\nSealed box.\n\nFree delivery in Addis.",
        key_facts=tuple(KeyFact(**f) for f in FACTS),
        highlights=tuple(Highlight(**h) for h in HIGHLIGHTS + HIGHLIGHTS),
        business_ideas=(),
        images_small=(SMALL, SMALL2),
    )


def test_a_kit_with_every_field() -> None:
    spec = _parse(_kit(keyFacts=FACTS[:2], businessIdeas=IDEAS, description="Start a game zone.")).spec()
    assert spec.items == (
        KitItem(2, '43" Smart TV', "Wall mount included", 7_600_000, None),
        KitItem(2, "PlayStation 5", "Disc edition, 1 TB", 13_600_000, None),
        KitItem(4, "DualSense controller", None, 1_800_000, SMALL),
    )
    assert spec.content.business_ideas == tuple(IDEAS) and spec.content.highlights == ()


def test_the_defaults_are_empty() -> None:
    spec = _parse(_body()).spec()
    assert spec.content == ProductContent()
    assert _parse(_body(description=None, keyFacts=[], highlights=[], imagesSmall=[])).spec() == spec


def test_a_kit_with_no_values_and_notes_only() -> None:
    items = [{"qty": 1, "name": "Chair", "note": "Steel frame"}, {"qty": 2, "name": "Mirror"}]
    spec = _parse(_kit(items=items, referencePriceSantim=None)).spec()  # no values: no sum, any reference
    assert [i.value_santim for i in spec.items] == [None, None]


def test_items_may_be_worth_zero() -> None:
    items = [{**GAME_ZONE[0], "valueSantim": 23_000_000}, {"qty": 1, "name": "Gift poster", "valueSantim": 0}]
    assert _parse(_kit(items=items)).spec().items[1].value_santim == 0


def test_images_small_needs_image_small() -> None:
    """Contract-keeper MINOR 3: the contract's "the first is `imageSmall`" holds for every new product."""
    assert _locs(_body(imagesSmall=[SMALL, SMALL2])) == [["imagesSmall"]]
    assert _locs(_body(imagesSmall=[SMALL, SMALL2], imageSmall="http://cdn.example.et/x.webp")) == [
        ["imageSmall"]
    ]  # an imageSmall that failed its own check: its 422 is enough


# ------------------------------------------------------------------ refused, each naming its field
@pytest.mark.parametrize(
    ("overrides", "loc"),
    [
        ({"description": "x" * 601}, ["description"]),
        ({"description": ""}, ["description"]),
        ({"description": "a\nb\nc\nd\ne"}, ["description"]),  # 4 breaks
        ({"description": "a\r\nb"}, ["description"]),
        ({"description": "a\u2028b"}, ["description"]),
        ({"description": " leading blank"}, ["description"]),
        ({"description": "Call 0911234567 now"}, ["description"]),
        ({"description": "See shop.com for more"}, ["description"]),
        ({"description": "Ask on t.me/someone"}, ["description"]),
        ({"description": "write to a@b.et"}, ["description"]),
        ({"description": "a\tb"}, ["description"]),
        ({"keyFacts": FACTS + FACTS[:1]}, ["keyFacts"]),
        ({"keyFacts": [{"value": "x" * 13, "label": "Screen"}]}, ["keyFacts", 0, "value"]),
        ({"keyFacts": [{"value": "55", "label": "x" * 29}]}, ["keyFacts", 0, "label"]),
        ({"keyFacts": [{"value": "", "label": "Screen"}]}, ["keyFacts", 0, "value"]),
        ({"keyFacts": [{"value": "55", "label": "two\nlines"}]}, ["keyFacts", 0, "label"]),
        ({"keyFacts": [{"value": "55"}]}, ["keyFacts", 0, "label"]),
        ({"keyFacts": [{"value": "55", "label": "Screen", "icon": "tv"}]}, ["keyFacts", 0, "icon"]),
        ({"highlights": HIGHLIGHTS * 2 + HIGHLIGHTS[:1]}, ["highlights"]),
        ({"highlights": [{"title": "x" * 41, "line": "ok"}]}, ["highlights", 0, "title"]),
        ({"highlights": [{"title": "ok", "line": "x" * 121}]}, ["highlights", 0, "line"]),
        ({"highlights": [{"title": "ok", "line": "drop.et/x"}]}, ["highlights", 0, "line"]),
        ({"businessIdeas": IDEAS}, ["businessIdeas"]),  # a PRODUCT's
        ({"imagesSmall": [SMALL]}, ["imagesSmall"]),  # 1 for 2 images
        ({"imagesSmall": [SMALL, SMALL2, SMALL]}, ["imagesSmall"]),
        ({"imagesSmall": [SMALL2, SMALL], "imageSmall": SMALL}, ["imagesSmall"]),  # first isn't imageSmall
        ({"imagesSmall": [SMALL, "http://cdn.example.et/x.webp"]}, ["imagesSmall", 1]),
        # security M1: a letter or a digit, never a blank-looking tile (a Hangul filler, a braille blank)
        ({"description": "\u3164"}, ["description"]),
        ({"keyFacts": [{"value": "\u3164", "label": "Screen"}]}, ["keyFacts", 0, "value"]),
        ({"keyFacts": [{"value": "55", "label": "\u2800"}]}, ["keyFacts", 0, "label"]),
        ({"highlights": [{"title": "\u2800\u2800", "line": "ok"}]}, ["highlights", 0, "title"]),
        ({"highlights": [{"title": "ok", "line": "\u3164 \u2800"}]}, ["highlights", 0, "line"]),
    ],
)
def test_product_rules(overrides: dict[str, Any], loc: list[str | int]) -> None:
    assert _locs(_body(**overrides)) == [loc]


@pytest.mark.parametrize(
    ("overrides", "loc"),
    [
        ({"highlights": HIGHLIGHTS}, ["highlights"]),  # a KIT's
        ({"businessIdeas": IDEAS + IDEAS[:1]}, ["businessIdeas"]),
        ({"businessIdeas": ["x" * 101]}, ["businessIdeas", 0]),
        ({"businessIdeas": [""]}, ["businessIdeas", 0]),
        ({"businessIdeas": ["Call 0911234567"]}, ["businessIdeas", 0]),
        ({"items": [{**GAME_ZONE[0], "note": "x" * 81}, *GAME_ZONE[1:]]}, ["items", 0, "note"]),
        ({"items": [{**GAME_ZONE[0], "note": "two\nlines"}, *GAME_ZONE[1:]]}, ["items", 0, "note"]),
        ({"items": [{**GAME_ZONE[0], "valueSantim": -1}, *GAME_ZONE[1:]]}, ["items", 0, "valueSantim"]),
        (
            {"items": [{**GAME_ZONE[0], "valueSantim": 1_000_000_001}, *GAME_ZONE[1:]]},
            ["items", 0, "valueSantim"],
        ),
        (
            {"items": [{**GAME_ZONE[0], "imageSmall": "https://x.example/a b.webp"}, *GAME_ZONE[1:]]},
            ["items", 0, "imageSmall"],
        ),
        ({"items": [{**GAME_ZONE[0], "icon": "tv"}, *GAME_ZONE[1:]]}, ["items", 0, "icon"]),
        ({"businessIdeas": ["\u2800"]}, ["businessIdeas", 0]),  # security M1
        ({"items": [{**GAME_ZONE[0], "note": "\u3164"}, *GAME_ZONE[1:]]}, ["items", 0, "note"]),
    ],
)
def test_kit_rules(overrides: dict[str, Any], loc: list[str | int]) -> None:
    assert _locs(_kit(**overrides)) == [loc]


@pytest.mark.parametrize(
    "overrides",
    [
        # some valued, some not
        {
            "items": [
                GAME_ZONE[0],
                {k: v for k, v in GAME_ZONE[1].items() if k != "valueSantim"},
                GAME_ZONE[2],
            ]
        },
        {"items": [*GAME_ZONE[:2], {**GAME_ZONE[2], "valueSantim": None}]},
        # the sum isn't the reference price (by one santim either way), or there is none
        {"referencePriceSantim": 23_000_001},
        {"referencePriceSantim": 22_999_999},
        {"referencePriceSantim": None},
    ],
)
def test_item_values_all_or_none_adding_up(overrides: dict[str, Any]) -> None:
    assert _locs(_kit(**overrides)) == [["items"]]


def test_a_bad_reference_price_is_its_own_422() -> None:
    """The sum isn't checked against a reference price that failed its own check (no second error)."""
    assert _locs(_kit(referencePriceSantim=-5)) == [["referencePriceSantim"]]


# ------------------------------------------------------------------ image hosts
def test_the_new_pictures_obey_the_host_list() -> None:
    spec = _parse(
        _kit(
            items=[*GAME_ZONE[:2], {**GAME_ZONE[2], "imageSmall": "https://evil.example/c.webp"}],
            imageSmall="https://cdn.example.et/s.webp",
            imagesSmall=["https://cdn.example.et/s.webp", "https://evil.example/s2.webp"],
        )
    ).spec()
    with pytest.raises(ProblemError) as caught:
        check_image_hosts(spec, frozenset({"cdn.example.et"}))
    assert [e["loc"] for e in caught.value.extra["errors"]] == [
        ["body", "imagesSmall", 1],
        ["body", "items", 2, "imageSmall"],
    ]
    allowed = _parse(_kit(imageSmall=SMALL, imagesSmall=[SMALL, SMALL2])).spec()
    check_image_hosts(allowed, frozenset({"cdn.example.et"}))


# ------------------------------------------------------------------ the key hash and the stored answer
def test_old_bodies_hash_as_before() -> None:
    """Plan D7: a body without B36's members hashes as 0.13.44 stored it (the defaults and an item's null
    keys are left out); a body with content hashes otherwise."""
    old_kit = [{k: v for k, v in i.items() if k in ("qty", "name")} for i in GAME_ZONE]
    plain = hashed_body(_parse(_body()))
    assert not {"imagesSmall", "description", "keyFacts", "highlights", "businessIdeas"} & set(plain)
    assert "kind" not in plain and "items" not in plain
    kit = hashed_body(_parse(_kit(items=old_kit, referencePriceSantim=None)))
    assert kit["items"] == old_kit
    assert hashed_body(_parse(_body(keyFacts=FACTS))) != plain
    assert hashed_body(_parse(_kit()))["items"][2] == GAME_ZONE[2]


# 0.13.44's digests of these bodies (main's `hashed_body`, computed on main before the merge): pinned, so a
# retry across the deploy keeps replaying (contract-keeper NIT 9)
BEFORE_DIGESTS = {
    "product": "417216b3f1d534abc56ee43b1492be99678dff7efdc1f29e339df1132fe45d3f",
    "kit": "aec1e4441d8410669830150dbaec5433b387485ea29420f6dcdc77b96efb4a66",
}


def test_old_bodies_keep_their_digest() -> None:
    product = _body(images=[IMG], specs={"Screen": "55 inch", "Brand": "LG"})
    kit = {
        **{k: v for k, v in product.items() if k not in ("specs", "referencePriceSantim")},
        "name": "Game zone kit",
        "category": "GAMING",
        "kind": "KIT",
        "items": [{"qty": 2, "name": "TV"}, {"qty": 4, "name": "Pad"}],
        "images": ["https://cdn.example.et/p/kit.webp"],
    }
    digests = {
        name: request_hash("POST", "/admin/products", hashed_body(_parse(body))).hex()
        for name, body in (("product", product), ("kit", kit))
    }
    assert digests == BEFORE_DIGESTS


def test_a_stored_answer_from_before_reads_as_0_13_45() -> None:
    old = {"id": "x", "kind": "KIT", "items": [{"qty": 1, "name": "Chair"}], "specs": {}}
    assert stored_answer(old) == {
        **old,
        "items": [{"qty": 1, "name": "Chair", "note": None, "valueSantim": None, "imageSmall": None}],
        "imagesSmall": [],
        "description": None,
        "keyFacts": [],
        "highlights": [],
        "businessIdeas": [],
    }
    older = stored_answer({"id": "y"})  # 0.13.40: no kind either
    assert (older["kind"], older["items"], older["keyFacts"]) == ("PRODUCT", [], [])
    new = {"id": "z", "kind": "PRODUCT", "items": [], "keyFacts": FACTS}
    assert stored_answer(new) == new


def test_a_stored_drop_answer_from_before_has_joined_last_hour() -> None:
    """Contract-keeper MINOR 1: a `POST /admin/drops` answer stored by 0.13.44 replays with `joinedLastHour`
    (now required): 0, the drop was a DRAFT."""
    old = {"id": "d", "status": "DRAFT", "registeredCount": 0}
    assert stored_drop_answer(old) == {**old, "joinedLastHour": 0}
    new = {**old, "joinedLastHour": 0}
    assert stored_drop_answer(new) == new
    assert stored_drop_answer(["not", "a", "dict"]) == ["not", "a", "dict"]


# ------------------------------------------------------------------ stored shapes and the key order
def test_items_store_only_the_keys_with_a_value() -> None:
    items = (KitItem(1, "Chair"), KitItem(2, "TV", "55 inch", 100, SMALL))
    stored = items_json(items)
    assert stored == (
        '[{"qty": 1, "name": "Chair"}, {"qty": 2, "name": "TV", "note": "55 inch", "valueSantim": 100, '
        f'"imageSmall": "{SMALL}"}}]'
    )
    assert kit_items(stored) == items


def test_content_and_specs_read_back() -> None:
    content = content_of("About", '[{"value": "4K", "label": "HDR"}]', "[]", '["Charge per hour."]', [SMALL])
    assert content == ProductContent("About", (KeyFact("4K", "HDR"),), (), ("Charge per hour.",), (SMALL,))
    specs = {
        "Brand": "LG",
        "Screen": "55 inch",
        "Smart system": "webOS",
        "Ports": "3 HDMI",
        "In the box": "x",
    }
    order = list(specs)
    assert list(ordered_specs(dict(sorted(specs.items())), order)) == order  # the admin's order
    assert list(ordered_specs('{"b": "1", "a": "2"}', None)) == ["b", "a"]  # before 0028: as stored


def test_specs_keep_the_order_sent() -> None:
    specs = {"Screen": "55 inch", "Brand": "LG", "Ports": "3 HDMI"}
    assert list(_parse(_body(specs=specs)).spec().specs) == ["Screen", "Brand", "Ports"]


# ------------------------------------------------------------------ the bounds agree
def test_the_bounds_are_the_contracts_and_0028s() -> None:
    m0028 = importlib.import_module("migrations.versions.0028_product_content")
    product = SCHEMAS["Product"]["properties"]
    create = SCHEMAS["AdminProductCreate"]["properties"]
    fact, highlight, item = (SCHEMAS[n]["properties"] for n in ("KeyFact", "Highlight", "KitItem"))
    pairs = [
        (p.DESCRIPTION_MAX, product["description"]["maxLength"], m0028.DESCRIPTION_MAX),
        (p.DESCRIPTION_MAX, create["description"]["maxLength"], m0028.DESCRIPTION_MAX),
        (p.DESCRIPTION_BREAKS_MAX, 3, m0028.DESCRIPTION_BREAKS_MAX),
        (p.KEY_FACTS_MAX, create["keyFacts"]["maxItems"], m0028.KEY_FACTS_MAX),
        (p.KEY_FACTS_MAX, product["keyFacts"]["maxItems"], m0028.KEY_FACTS_MAX),
        (p.FACT_VALUE_MAX, fact["value"]["maxLength"], m0028.FACT_VALUE_MAX),
        (p.FACT_LABEL_MAX, fact["label"]["maxLength"], m0028.FACT_LABEL_MAX),
        (p.HIGHLIGHTS_MAX, create["highlights"]["maxItems"], m0028.HIGHLIGHTS_MAX),
        (p.HIGHLIGHT_TITLE_MAX, highlight["title"]["maxLength"], m0028.HIGHLIGHT_TITLE_MAX),
        (p.HIGHLIGHT_LINE_MAX, highlight["line"]["maxLength"], m0028.HIGHLIGHT_LINE_MAX),
        (p.IDEAS_MAX, create["businessIdeas"]["maxItems"], m0028.IDEAS_MAX),
        (p.IDEA_MAX, create["businessIdeas"]["items"]["maxLength"], m0028.IDEA_MAX),
        (p.NOTE_MAX, item["note"]["maxLength"], m0028.NOTE_MAX),
        (1_000_000_000, item["valueSantim"]["maximum"], m0028.VALUE_MAX),
        (p.IMAGE_URL_PATTERN, SCHEMAS["ProductImageUrl"]["pattern"], m0028.HTTPS_URL),
        (p.MAX_URL, SCHEMAS["ProductImageUrl"]["maxLength"], m0028.MAX_URL),
    ]
    for code, contract, migration in pairs:
        assert code == contract == migration
    assert (item["valueSantim"]["minimum"], create["imagesSmall"]["maxItems"]) == (0, 10)
    assert "joinedLastHour" in SCHEMAS["DropDetail"]["allOf"][1]["required"]
    assert {"imagesSmall", "description", "keyFacts", "highlights", "businessIdeas"} <= set(
        SCHEMAS["AdminProduct"]["required"]
    )
    for name in ("imagesSmall", "description", "keyFacts", "highlights", "businessIdeas"):
        assert create[name]["default"] in ([], None), name
