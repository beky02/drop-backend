"""B23e (contract 0.13.14) vs `contracts/openapi.yaml` beyond path drift: every answer of `GET /share/{code}`
has the status and content type the contract declares (200, 302 and 404 HTML; 503 problem+json, as the B05
file checks it), a 302's `Location` matches its pattern, and `GET /drops/{dropId}/share`'s url is the share
page, https only (request 013)."""

from __future__ import annotations

import re
from contextlib import AsyncExitStack
from typing import Any

import pytest

from app.modules.public_log.router import SHARE_MAX_IN_FLIGHT
from tests._api import ApiRig
from tests.contract.test_b05_responses_match_contract import check

SHARE_PAGE = "/share/{code}"
CRAWLER = {"User-Agent": "facebookexternalhit/1.1"}


def _declared(contract: dict[str, Any], status: int, method: str = "get") -> dict[str, Any]:
    response: dict[str, Any] = contract["paths"][SHARE_PAGE][method]["responses"][str(status)]
    return response


def test_the_share_page_is_html_and_public(contract: dict[str, Any]) -> None:
    for method in ("get", "head"):
        op = contract["paths"][SHARE_PAGE][method]
        assert (op["security"], op["tags"]) == ([], ["share"])  # a tag of its own: not the app's to call
    for status in (200, 302, 404):
        assert set(_declared(contract, status)["content"]) == {"text/html"}
    location = _declared(contract, 302)["headers"]["Location"]["schema"]
    assert location["pattern"] == "^https://"
    share = contract["paths"]["/drops/{dropId}/share"]["get"]["responses"]["200"]
    url = share["content"]["application/json"]["schema"]["properties"]["url"]
    assert (url["pattern"], url["format"]) == ("^https://", "uri")


@pytest.mark.slow
async def test_b23e_answers_match_contract(api: ApiRig, contract: dict[str, Any]) -> None:
    c, seen = api.client, set[str]()
    session = await api.consented_session()
    drop = await api.scheduled_drop(entry_fee_santim=0)
    code = (await c.get(f"/v1/drops/{drop}")).json()["code"]

    share = await c.get(f"/v1/drops/{drop}/share", headers=api.bearer(session))
    check(contract, "GET", "/drops/{dropId}/share", share, seen)
    assert re.fullmatch(r"https://[^/?#]+/d/DR-[0-9A-HJKMNP-TV-Z]{5}", share.json()["url"]), share.json()

    answers = [
        await c.get(f"/v1/share/{code}", headers=CRAWLER),
        await c.get(f"/v1/share/{code}", follow_redirects=False),
        await c.get("/v1/share/not-a-code", headers=CRAWLER),
        await c.get("/v1/share/DR-ZZZZZ", headers=CRAWLER),
    ]
    for resp in answers:
        declared = _declared(contract, resp.status_code)
        assert resp.headers["content-type"].split(";")[0] in declared["content"], resp.headers
        seen.add(f"GET {SHARE_PAGE} {resp.status_code}")
        if resp.status_code == 302:
            pattern = declared["headers"]["Location"]["schema"]["pattern"]
            assert re.match(pattern, resp.headers["location"]), resp.headers["location"]

    heads = [
        await c.head(f"/v1/share/{code}", headers=CRAWLER),
        await c.head(f"/v1/share/{code}", follow_redirects=False),
        await c.head("/v1/share/not-a-code"),
    ]
    for resp in heads:  # HEAD (some unfurlers ask with it first): the statuses declared, no body
        declared = _declared(contract, resp.status_code, "head")
        assert resp.content == b"", resp.content[:100]
        seen.add(f"HEAD {SHARE_PAGE} {resp.status_code}")
        if resp.status_code == 302:
            assert re.match(declared["headers"]["Location"]["schema"]["pattern"], resp.headers["location"])

    app = getattr(c, "_transport").app  # noqa: B009 - the in-process app behind the test client
    async with AsyncExitStack() as held:  # the crawler reads' cap, made by the first crawler read above
        for _ in range(SHARE_MAX_IN_FLIGHT):
            await held.enter_async_context(app.state.share_in_flight.slot())
        check(contract, "GET", SHARE_PAGE, await c.get(f"/v1/share/{code}", headers=CRAWLER), seen)

    assert seen == {
        "GET /drops/{dropId}/share 200",
        f"GET {SHARE_PAGE} 200",
        f"GET {SHARE_PAGE} 302",
        f"GET {SHARE_PAGE} 404",
        f"GET {SHARE_PAGE} 503",
        f"GET {SHARE_PAGE} 503 INTERNAL",
        f"HEAD {SHARE_PAGE} 200",
        f"HEAD {SHARE_PAGE} 302",
        f"HEAD {SHARE_PAGE} 404",
    }
