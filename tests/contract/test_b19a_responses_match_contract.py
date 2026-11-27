"""B19a (contract 0.13.7) vs `contracts/openapi.yaml` beyond path drift, as the B05 file does: every answer of
the code and catalogue flows validates against the schema its status declares (now with `code`, `category` and
`referencePriceSantim` required), problem codes are the listed ones, and the image sizes are https URLs."""

from __future__ import annotations

import re
from typing import Any

import pytest

from tests._api import ApiRig
from tests.contract.test_b05_responses_match_contract import check

pytestmark = pytest.mark.slow
HTTPS = re.compile(r"^https://\S+$")
SMALL, MEDIUM = "https://cdn.drop.example/p/a17-160.webp", "https://cdn.drop.example/p/a17-720.webp"


def _sizes_are_https(body: Any) -> int:
    """How many `imageSmall` / `imageMedium` values the body holds; each is an https URL (the pattern)."""
    found = 0
    if isinstance(body, dict):
        for key, value in body.items():
            if key in ("imageSmall", "imageMedium"):
                assert isinstance(value, str) and HTTPS.match(value), (key, value)
                found += 1
            found += _sizes_are_https(value)
    elif isinstance(body, list):
        found += sum(_sizes_are_https(item) for item in body)
    return found


async def test_b19a_bodies_match_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    c, seen = api.client, set[str]()
    session = await api.consented_session()
    with_sizes = await api.product(category="PHONE", image_small=SMALL, image_medium=MEDIUM)
    without = await api.product(category="AIRTIME")

    created = await c.post(
        "/v1/admin/drops",
        json=await api.drop_body(with_sizes, entry_fee_santim=0),
        headers=api.admin_headers("OPS"),
    )
    check(contract, "POST", "/admin/drops", created, seen)
    code = created.json()["code"]
    await api.publish(created.json()["id"])
    plain = await api.scheduled_drop(product_id=without, entry_fee_santim=0)
    draft = await api.create_drop(await api.drop_body(without, entry_fee_santim=0))

    listed = await c.get("/v1/drops", params={"status": "upcoming"})
    check(contract, "GET", "/drops", listed, seen)
    assert _sizes_are_https(listed.json()) == 2
    for path, op, headers in (
        (f"/v1/drops/{created.json()['id']}", "/drops/{dropId}", {}),
        (f"/v1/drops/{plain}", "/drops/{dropId}", {}),
        (f"/v1/drops/by-code/{code}", "/drops/by-code/{code}", {}),
        (f"/v1/drops/by-code/{code.lower()[3:]}", "/drops/by-code/{code}", api.bearer(session)),
        (f"/v1/drops/by-code/{draft['code']}", "/drops/by-code/{code}", {}),  # 404: a DRAFT
        ("/v1/drops/by-code/7K2QU", "/drops/by-code/{code}", {}),  # 404: not a code
        (f"/v1/drops/by-code/{code}", "/drops/by-code/{code}", {"Authorization": "Bearer nope"}),  # 401
    ):
        resp = await c.get(path, headers=headers)
        check(contract, "GET", op, resp, seen)
        if resp.status_code == 200:
            assert resp.json()["code"] in (code, (await c.get(f"/v1/drops/{plain}")).json()["code"])
    share = await c.get(f"/v1/drops/{plain}/share", headers=api.bearer(session))
    check(contract, "GET", "/drops/{dropId}/share", share, seen)
    assert share.json()["url"].endswith("/drop?code=" + (await c.get(f"/v1/drops/{plain}")).json()["code"])

    assert {
        "POST /admin/drops 201",
        "GET /drops 200",
        "GET /drops/{dropId} 200",
        "GET /drops/by-code/{code} 200",
        "GET /drops/by-code/{code} 404 NOT_FOUND",
        "GET /drops/by-code/{code} 401 UNAUTHENTICATED",
        "GET /drops/{dropId}/share 200",
    } <= seen
