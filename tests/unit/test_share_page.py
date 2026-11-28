"""B23e: the share page's pure parts (`app/modules/public_log/share_page.py`): who is a link-preview crawler,
the copy by state, escaping, the image rule and the three pages (plan §2, criteria 1, 3, 10)."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from html.parser import HTMLParser

import pytest

from app.core.money import Santim
from app.modules.public_log import share_page
from app.modules.public_log.share_page import SharedDrop

SHARE_URL = "https://s.drop.et/d/DR-7K2Q9"
APP_URL = "https://app.drop.et/drop?code=DR-7K2Q9"
START = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)  # 18:00 in Addis


def _drop(
    status: str = "SCHEDULED",
    *,
    name: str = "Galaxy A17",
    fee: int = 1000,
    image: str = "https://cdn.drop.example/p/a17.jpg",
    medium: str | None = "https://cdn.drop.example/p/a17-720.webp",
) -> SharedDrop:
    return share_page.shared_drop(
        code="DR-7K2Q9",
        status=status,
        start_at=START,
        entry_fee_santim=Santim(fee),
        product_name=name,
        images=(image,),
        image_medium=medium,
    )


class _Tags(HTMLParser):
    """The page's `<meta>` tags (property or name → content), `<html lang>`, the links and the text."""

    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, str] = {}
        self.links: list[str] = []
        self.lang: str | None = None
        self.text: list[str] = []
        self.tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        a = {k: v or "" for k, v in attrs}
        if tag == "meta" and ("property" in a or "name" in a):
            self.meta[a.get("property") or a["name"]] = a.get("content", "")
        if tag == "a":
            self.links.append(a["href"])
        if tag == "html":
            self.lang = a.get("lang")

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.text.append(data.strip())


def _parse(page: str) -> _Tags:
    tags = _Tags()
    tags.feed(page)
    return tags


# ------------------------------------------------------------------ who is a crawler (criterion 10)
@pytest.mark.parametrize(
    "agent",
    [
        "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
        "facebookexternalhit/1.1 Facebot Twitterbot/1.0",  # iMessage
        "Facebot",
        "Twitterbot/1.0",
        "WhatsApp/2.23.20.0 A",
        "WhatsApp/2",  # Signal's preview fetch
        "TelegramBot (like TwitterBot)",
        "Slackbot-LinkExpanding 1.0 (+https://api.slack.com/robots)",
        "Slack-ImgProxy (+https://api.slack.com/robots)",
        "LinkedInBot/1.0 (compatible; Mozilla/5.0; Apache-HttpClient +http://www.linkedin.com)",
        "Mozilla/5.0 (compatible; Discordbot/2.0; +https://discordapp.com)",
        "Mozilla/5.0 (Windows NT 6.1; WOW64) SkypeUriPreview Preview/0.5",  # Skype, Teams
        "Viber/18.0",
        "Mozilla/5.0 (compatible; vkShare; +http://vk.com/dev/Share)",
        "redditbot/1.0",
        "Mozilla/5.0 (compatible; Embedly/0.2; +http://support.embed.ly/)",
        "Iframely/1.3.1 (+https://iframely.com/docs/about)",
        "http.rb/5.1.1 (Mastodon/4.2.0; +https://mastodon.social/)",
        "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
        "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
        "Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/13.1.1 Safari/605.1.15 "
        "(Applebot/0.1)",
        "TELEGRAMBOT",  # any case
    ],
)
def test_preview_agents(agent: str) -> None:
    assert share_page.is_preview_agent(agent)


@pytest.mark.parametrize(
    "agent",
    [
        "",
        "Mozilla/5.0 (Linux; Android 13; SM-A145F) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 "
        "Mobile Safari/537.36",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
        "Version/17.1 Mobile/15E148 Safari/604.1",
        # Telegram's in-app browser: the phone's own webview, nothing of TelegramBot
        "Mozilla/5.0 (Linux; Android 12; TECNO KH7 Build/SP1A; wv) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Version/4.0 Chrome/119.0 Mobile Safari/537.36",
        # Facebook's and Messenger's in-app browsers
        "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
        "Mobile/15E148 [FBAN/FBIOS;FBAV/430.0;FBBV/1;FBDV/iPhone14,5;FBMD/iPhone;FBSN/iOS;FBSV/16.6]",
        "Mozilla/5.0 (Linux; Android 11; Infinix X689) AppleWebKit/537.36 Chrome/118.0 Mobile Safari/537.36 "
        "[FB_IAB/Orca-Android;FBAV/430.0.0.0;]",
        # a phone brand that ends in "bot": no generic "bot" rule
        "Mozilla/5.0 (Linux; Android 10; CUBOT X30 Build/QP1A) AppleWebKit/537.36 Chrome/119.0 "
        "Mobile Safari/537.36",
        "curl/8.4.0",
    ],
)
def test_browsers_are_people(agent: str) -> None:
    assert not share_page.is_preview_agent(agent)


def test_a_long_user_agent_is_read_only_so_far() -> None:
    """The header is read up to `USER_AGENT_MAX` characters: a name past it isn't looked for."""
    assert share_page.is_preview_agent("x" * (share_page.USER_AGENT_MAX - 11) + "TelegramBot")
    assert not share_page.is_preview_agent("x" * share_page.USER_AGENT_MAX + "TelegramBot")


# ------------------------------------------------------------------ the copy (D5) and the tags (criterion 1)
@pytest.mark.parametrize(
    ("status", "fee", "description"),
    [
        ("SCHEDULED", 1000, "Goes live 30/11 18:00 (Addis time). Entry ETB 10. The last bidder wins it."),
        ("SCHEDULED", 0, "Goes live 30/11 18:00 (Addis time). Entry free. The last bidder wins it."),
        ("LIVE", 1250, "Live now. Entry ETB 12.50. The last bidder wins it."),
        ("PAUSED", 1000, "Live now. Entry ETB 10. The last bidder wins it."),
        ("AWARDED", 1000, "This drop has ended."),
        ("FULFILLED", 1000, "This drop has ended."),
        ("FORFEITED", 1000, "This drop has ended."),
        ("NO_WINNER", 1000, "This drop has ended."),
        ("CANCELLED", 1000, "This drop was cancelled."),
        ("POSTPONED", 1000, "This drop was postponed."),
    ],
)
def test_the_copy_follows_the_state(status: str, fee: int, description: str) -> None:
    tags = _parse(share_page.preview_page(_drop(status, fee=fee), share_url=SHARE_URL, app_url=APP_URL))
    assert tags.meta["og:description"] == tags.meta["description"] == description
    assert tags.meta["twitter:description"] == description
    assert tags.meta["og:title"] == tags.meta["twitter:title"] == "Galaxy A17 on DROP"


def test_a_crawler_page_has_the_preview_tags() -> None:
    page = share_page.preview_page(_drop(), share_url=SHARE_URL, app_url=APP_URL)
    tags = _parse(page)
    assert tags.lang == "en"  # O8
    assert tags.meta["og:url"] == SHARE_URL
    assert tags.meta["og:site_name"] == "DROP"
    assert tags.meta["og:type"] == "website"
    assert tags.meta["og:image"] == tags.meta["twitter:image"] == "https://cdn.drop.example/p/a17-720.webp"
    assert tags.meta["twitter:card"] == "summary_large_image"
    assert tags.meta["robots"] == "noindex"
    assert tags.links == [APP_URL]
    assert "script" not in tags.tags and "<link" in page  # the canonical link, never a script
    assert re.search(r'<link rel="canonical" href="https://s\.drop\.et/d/DR-7K2Q9">', page)


def test_the_main_image_when_there_is_no_medium_one() -> None:
    tags = _parse(share_page.preview_page(_drop(medium=None), share_url=SHARE_URL, app_url=APP_URL))
    assert tags.meta["og:image"] == "https://cdn.drop.example/p/a17.jpg"


@pytest.mark.parametrize(
    ("image", "medium"),
    [
        ("http://cdn.drop.example/a.jpg", None),
        ("javascript:alert(1)", "data:image/png;base64,AAAA"),
        ("https://", None),
        ("https://cdn.drop.example/a b.jpg", None),
        ("https://cdn.drop.example/a.jpg\n", None),
    ],
)
def test_only_an_https_image_is_shown(image: str, medium: str | None) -> None:
    tags = _parse(
        share_page.preview_page(_drop(image=image, medium=medium), share_url=SHARE_URL, app_url=APP_URL)
    )
    assert "og:image" not in tags.meta and "twitter:image" not in tags.meta
    assert tags.meta["twitter:card"] == "summary"


def test_admin_text_is_escaped() -> None:
    """Criterion 3: the product's name and image URL are admin input, escaped in text and in attributes."""
    name = "<script>alert(1)</script> \"A17\" & 'more'"
    image = 'https://cdn.drop.example/a.jpg"><script>alert(2)</script>'
    page = share_page.preview_page(
        _drop(name=name, image=image, medium=None), share_url=SHARE_URL, app_url=APP_URL
    )
    assert "<script" not in page.lower()
    tags = _parse(page)
    assert tags.meta["og:title"] == f"{name} on DROP"
    assert "script" not in tags.tags
    assert f"{name} on DROP" in tags.text


def test_nothing_about_a_person_is_on_the_page() -> None:
    """O25: the page is built from the drop and the product only; `SharedDrop` holds nothing else."""
    assert set(SharedDrop.__dataclass_fields__) == {
        "code",
        "status",
        "start_at",
        "entry_fee_santim",
        "product_name",
        "image",
    }


# ------------------------------------------------------------------ the redirect and the 404 (D4)
def test_the_app_url_is_the_web_host_and_the_code_only() -> None:
    assert share_page.app_url("app.drop.et", "DR-7K2Q9") == APP_URL
    assert share_page.home_url("app.drop.et") == "https://app.drop.et/"


def test_the_redirect_body_links_to_the_app() -> None:
    tags = _parse(share_page.redirect_page(APP_URL))
    assert tags.links == [APP_URL]
    assert "script" not in tags.tags


def test_the_not_found_page() -> None:
    tags = _parse(share_page.not_found_page("https://app.drop.et/"))
    assert tags.links == ["https://app.drop.et/"]
    assert tags.meta["robots"] == "noindex"
    assert "og:title" not in tags.meta
    assert tags.lang == "en"


def test_headers_load_and_run_nothing() -> None:
    """D9: no script, style, image, frame or form loads from the page; never sniffed; varies by agent."""
    headers = share_page.HEADERS
    csp = headers["Content-Security-Policy"]
    assert csp.startswith("default-src 'none'")
    for directive in ("base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'"):
        assert directive in csp
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Referrer-Policy"] == "no-referrer"
    assert headers["Vary"] == "User-Agent"
