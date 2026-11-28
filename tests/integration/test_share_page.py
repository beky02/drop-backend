"""B23e: `GET /v1/share/{code}`, the share page, through the app (plan §2, criteria 1, 2, 4, 5 and D7): what a
link-preview crawler and a person get, that only a crawler's answer reads the database, and its cap. The share
host's ingress (its rewrite of `/d/<code>`, its 60 s cache) is `tests/ingress`'."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from html.parser import HTMLParser
from typing import Any

import httpx
import pytest

from app.modules.public_log import router as public_log_router
from app.shared.db import tx
from tests._api import ApiRig
from tests._drops import insert_drop, move_status

pytestmark = pytest.mark.slow
CRAWLER = {"User-Agent": "TelegramBot (like TwitterBot)"}
PERSON = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 13; SM-A145F) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0 Mobile Safari/537.36"
}
MEDIUM = "https://cdn.drop.example/p/a17-720.webp"
WEB = "https://localhost:3000"  # WEB_HOST's and SHARE_HOST's defaults (the test settings keep them)
CSP = "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, str] = {}
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "meta" and ("property" in a or "name" in a):
            self.meta[a.get("property") or a["name"]] = a.get("content", "")
        if tag == "a":
            self.links.append(a["href"])


def _page(resp: httpx.Response) -> _Page:
    page = _Page()
    page.feed(resp.text)
    return page


def _is_html(resp: httpx.Response) -> None:
    """Every answer of the route: HTML, never cached by the app itself (D2: the share host's ingress decides),
    keyed on the User-Agent, loading and running nothing (D9)."""
    assert resp.headers["content-type"] == "text/html; charset=utf-8", resp.headers
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["vary"] == "User-Agent"
    assert resp.headers["content-security-policy"] == CSP
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert "set-cookie" not in resp.headers


async def _share(api: ApiRig, code: str, headers: dict[str, str] | None = None) -> httpx.Response:
    return await api.client.get(f"/v1/share/{code}", headers=headers or {}, follow_redirects=False)


async def _code(api: ApiRig, drop: uuid.UUID) -> str:
    code: str = (await api.client.get(f"/v1/drops/{drop}")).json()["code"]
    return code


async def _scheduled(api: ApiRig, **product: Any) -> tuple[uuid.UUID, str]:
    drop = await api.scheduled_drop(product_id=await api.product(**product), entry_fee_santim=1000)
    return drop, await _code(api, drop)


# ------------------------------------------------------------------ a crawler (criterion 1)
async def test_a_crawler_gets_the_preview_page(api: ApiRig) -> None:
    _, code = await _scheduled(api, name="Galaxy A17", image_medium=MEDIUM)
    resp = await _share(api, code, CRAWLER)
    assert resp.status_code == 200, resp.text
    _is_html(resp)
    page = _page(resp)
    assert page.meta["og:title"] == "Galaxy A17 on DROP"
    assert page.meta["og:url"] == f"{WEB}/d/{code}"  # the share link itself (SHARE_URL_TEMPLATE's default)
    assert page.meta["og:image"] == MEDIUM
    description = page.meta["og:description"]
    assert description.startswith("Goes live ") and "(Addis time). Entry ETB 10." in description
    assert page.links == [f"{WEB}/drop?code={code}"]


async def test_the_page_is_the_same_for_everyone(api: ApiRig) -> None:
    """O25: no session, cookie or token is read: a signed-in sharer, a bad token and nobody get one page."""
    session = await api.consented_session()
    _, code = await _scheduled(api, image_medium=MEDIUM)
    bodies = set()
    for extra in (
        {},
        {**api.bearer(session), "Cookie": "session=abc"},
        {"Authorization": "Bearer not-a-token"},  # never read: no 401
    ):
        resp = await _share(api, code, {**CRAWLER, **extra})
        assert resp.status_code == 200, resp.text
        bodies.add(resp.content)
    assert len(bodies) == 1
    handle = (await api.me(session)).get("handle")
    assert handle and handle not in next(iter(bodies)).decode()


async def test_the_copy_follows_the_drop_state(api: ApiRig) -> None:
    async with tx(api.engine) as conn:
        product = await api.product()
        live, _ = await insert_drop(conn, product)
        cancelled, _ = await insert_drop(conn, product)
        await move_status(conn, live, "LIVE")
        await move_status(conn, cancelled, "CANCELLED")
    for drop, says in ((live, "Live now. Entry ETB 10."), (cancelled, "This drop was cancelled.")):
        resp = await _share(api, await _code(api, drop), CRAWLER)
        assert resp.status_code == 200, resp.text
        assert _page(resp).meta["og:description"].startswith(says)


# ------------------------------------------------------------------ a person (criterion 2)
@pytest.mark.parametrize("headers", [PERSON, {}], ids=["a-browser", "no-user-agent"])
async def test_a_person_is_sent_to_the_app(api: ApiRig, headers: dict[str, str]) -> None:
    _, code = await _scheduled(api)
    resp = await _share(api, code, headers)
    assert resp.status_code == 302, resp.text
    assert resp.headers["location"] == f"{WEB}/drop?code={code}"
    _is_html(resp)
    assert _page(resp).links == [f"{WEB}/drop?code={code}"]


async def test_head_is_answered_as_get(api: ApiRig) -> None:
    """Some link unfurlers ask with HEAD first: the same status and headers, no body."""
    _, code = await _scheduled(api)
    person = await api.client.head(f"/v1/share/{code}", headers=PERSON, follow_redirects=False)
    assert (person.status_code, person.headers["location"]) == (302, f"{WEB}/drop?code={code}")
    crawler = await api.client.head(f"/v1/share/{code}", headers=CRAWLER)
    assert crawler.status_code == 200
    _is_html(crawler)


@pytest.mark.parametrize(
    ("spelling", "canonical"),
    [("dr-7k2q9", "DR-7K2Q9"), ("7K2Q9", "DR-7K2Q9"), ("DR7K2Q9", "DR-7K2Q9"), ("dr-7kiqo", "DR-7K1Q0")],
)
async def test_any_spelling_redirects_to_the_canonical_code(
    api: ApiRig, spelling: str, canonical: str
) -> None:
    resp = await _share(api, spelling, PERSON)
    assert (resp.status_code, resp.headers["location"]) == (302, f"{WEB}/drop?code={canonical}")


@asynccontextmanager
async def _no_database(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    def refuse(*_: object) -> None:
        raise AssertionError("the share page read the database")

    with monkeypatch.context() as m:
        m.setattr(public_log_router, "snapshot", refuse)
        yield


async def test_the_redirect_reads_no_database(api: ApiRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """A viral link's clicks never touch the database: a person's 302 (any code, published or not) and a
    non-code's 404 are answered from the path; only a crawler's page reads (it fails here)."""
    async with _no_database(monkeypatch):
        assert (await _share(api, "DR-ZZZZZ", PERSON)).status_code == 302
        assert (await _share(api, "not-a-code", CRAWLER)).status_code == 404
        # the app's handler answers the planted error with a 500 (logged as unhandled_exception)
        assert (await _share(api, "DR-ZZZZZ", CRAWLER)).status_code == 500


# ------------------------------------------------------------------ 404 (criterion 5, D4)
@pytest.mark.parametrize("path", ["not-a-code", "DR-7K2QU", "DR-7K2Q9X", "x" * 13, "DR-7K2Q%20"])
@pytest.mark.parametrize("headers", [CRAWLER, PERSON], ids=["crawler", "person"])
async def test_not_a_code_is_404(api: ApiRig, path: str, headers: dict[str, str]) -> None:
    resp = await _share(api, path, headers)
    assert resp.status_code == 404, resp.text
    _is_html(resp)
    assert _page(resp).links == [f"{WEB}/"]
    assert "og:title" not in _page(resp).meta


async def test_an_unknown_or_draft_code_is_404_for_a_crawler(api: ApiRig) -> None:
    draft = await api.create_drop(await api.drop_body(entry_fee_santim=0))
    for code in (draft["code"], "DR-ZZZZZ"):
        resp = await _share(api, code, CRAWLER)
        assert resp.status_code == 404, resp.text
        _is_html(resp)
        assert _page(resp).links == [f"{WEB}/"]
        person = await _share(api, code, PERSON)  # sent on without a lookup: the app says "not found"
        assert (person.status_code, person.headers["location"]) == (302, f"{WEB}/drop?code={code}")


# ------------------------------------------------------------------ the cap (D7)
async def test_crawler_reads_are_capped(api: ApiRig) -> None:
    """Their own per-process cap (2: security review MINOR 2), made on the first crawler read: over it, 503 at
    once (problem+json, `Retry-After`); a person's 302 takes no slot."""
    _, code = await _scheduled(api)
    assert (await _share(api, code, CRAWLER)).status_code == 200  # the first read makes the cap
    app = getattr(api.client, "_transport").app  # noqa: B009 - the in-process app behind the test client
    cap = app.state.share_in_flight
    assert cap is not app.state.public_log_in_flight
    async with AsyncExitStack() as held:
        for _ in range(public_log_router.SHARE_MAX_IN_FLIGHT):
            await held.enter_async_context(cap.slot())
        busy = await _share(api, code, CRAWLER)
        assert (busy.status_code, busy.json()["code"], busy.headers["retry-after"]) == (503, "INTERNAL", "1")
        assert busy.headers["content-type"].startswith("application/problem+json")
        assert (await _share(api, code, PERSON)).status_code == 302
    assert cap.in_flight == 0
