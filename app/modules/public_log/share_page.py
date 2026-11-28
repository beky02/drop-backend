"""The share page (B23e, contract 0.13.14 `GET /share/{code}`): what a share link answers. Pure: no I/O.

A share link is `https://<SHARE_HOST>/d/<code>`; the share host's ingress serves it from
`GET /v1/share/{code}`.
- **A link-preview crawler** (`is_preview_agent`: a fixed list, matched case-insensitively) gets
  `preview_page`: Open Graph and Twitter tags from the drop's state and a link to the app. A crawler follows a
  redirect and reads the target's tags, so it is never sent on (plan D1).
- **Anyone else** is sent to `app_url` (302) with `redirect_page` as the body: built from `WEB_HOST` and the
  canonical code only, so it can't point anywhere else.
- A path that isn't a code, or (for a crawler) a code with no published drop: `not_found_page`.

Nothing about the sharer or the visitor is read or shown (O25): `SharedDrop` holds the drop and its product
only. English (O8); the copy is a draft for M6's copy review, like the share text. Every value is
HTML-escaped, in text and in attributes, and no page carries a script (`HEADERS`' policy lets nothing load or
run).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from urllib.parse import urlsplit

from app.core.limits import ADDIS_ABABA
from app.core.money import Santim, format_etb

# Link-preview fetchers, by a name in their User-Agent (plan D1, §8: an assumption, checked by hand on
# staging). No generic "bot": phone models end in it (CUBOT). An in-app browser with one of these names
# (Viber's) gets the preview page and its link: one tap more, never a broken preview.
PREVIEW_AGENTS: Final = re.compile(
    "facebookexternalhit|facebookcatalog|facebot|twitterbot|whatsapp|telegrambot|slackbot|slack-imgproxy"
    "|linkedinbot|discordbot|skypeuripreview|viber|vkshare|redditbot|embedly|iframely|mastodon"
    "|googlebot|bingbot|applebot|duckduckbot|yandexbot",
    re.IGNORECASE,
)
USER_AGENT_MAX: Final = 512  # the header is read up to here
IMAGE_URL_MAX: Final = 2048

UPCOMING: Final = "Goes live {when} (Addis time). Entry {fee}. The last bidder wins it."
LIVE: Final = "Live now. Entry {fee}. The last bidder wins it."
ENDED: Final = "This drop has ended."
COPY: Final[dict[str, str]] = {
    "SCHEDULED": UPCOMING,
    "LIVE": LIVE,
    "PAUSED": LIVE,
    "AWARDED": ENDED,
    "FULFILLED": ENDED,
    "FORFEITED": ENDED,
    "NO_WINNER": ENDED,
    "CLOSED": ENDED,  # reserved, never produced (DropStatus)
    "CANCELLED": "This drop was cancelled.",
    "POSTPONED": "This drop was postponed.",  # old drops only (B25)
}
DEFAULT_COPY: Final = "The last bidder wins it on DROP."
FREE: Final = "free"

# D9: the pages load and run nothing, are never sniffed or framed, and send no referrer on to the app. Each
# answer depends on the User-Agent (crawler or not), so a cache keys on it.
HEADERS: Final[dict[str, str]] = {
    "Content-Security-Policy": (
        "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Vary": "User-Agent",
}
MEDIA_TYPE: Final = "text/html; charset=utf-8"


@dataclass(frozen=True, slots=True)
class SharedDrop:
    """What the preview shows: the drop's code, state, start and entry fee, its product's name, one image."""

    code: str
    status: str
    start_at: datetime
    entry_fee_santim: Santim
    product_name: str
    image: str | None  # an https URL (`_https_url`), or None: no image tag


def shared_drop(
    *,
    code: str,
    status: str,
    start_at: datetime,
    entry_fee_santim: Santim,
    product_name: str,
    images: tuple[str, ...],
    image_medium: str | None,
) -> SharedDrop:
    """The preview's drop. Its image is `imageMedium` (720 px), else the main image, if it is an https URL."""
    candidates = [url for url in (image_medium, images[0] if images else None) if url is not None]
    image = next((url for url in candidates if _https_url(url)), None)
    return SharedDrop(code, status, start_at, entry_fee_santim, product_name, image)


def is_preview_agent(user_agent: str) -> bool:
    """A link-preview crawler, by its User-Agent (read up to `USER_AGENT_MAX` characters)."""
    return PREVIEW_AGENTS.search(user_agent[:USER_AGENT_MAX]) is not None


def app_url(web_host: str, code: str) -> str:
    """Where a person goes: the app's drop page, `https://<WEB_HOST>/drop?code=<canonical code>`."""
    return f"https://{web_host}/drop?code={code}"


def home_url(web_host: str) -> str:
    return f"https://{web_host}/"


def description(drop: SharedDrop) -> str:
    fee = FREE if drop.entry_fee_santim == 0 else format_etb(drop.entry_fee_santim)
    when = drop.start_at.astimezone(ADDIS_ABABA).strftime("%d/%m %H:%M")
    return COPY.get(drop.status, DEFAULT_COPY).format(when=when, fee=fee)


def title(drop: SharedDrop) -> str:
    return f"{drop.product_name} on DROP"


def preview_page(drop: SharedDrop, *, share_url: str, app_url: str) -> str:
    """The crawler's page: the tags (`og:url` is the share link itself: a crawler stays on it) and a link."""
    t, d = _e(title(drop)), _e(description(drop))
    image = ""
    if drop.image is not None:
        image = (
            f'<meta property="og:image" content="{_e(drop.image)}">\n'
            f'<meta name="twitter:image" content="{_e(drop.image)}">\n'
        )
    card = "summary_large_image" if drop.image is not None else "summary"
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="robots" content="noindex">\n'
        f"<title>{t}</title>\n"
        f'<meta name="description" content="{d}">\n'
        f'<link rel="canonical" href="{_e(share_url)}">\n'
        '<meta property="og:type" content="website">\n'
        '<meta property="og:site_name" content="DROP">\n'
        '<meta property="og:locale" content="en_US">\n'
        f'<meta property="og:url" content="{_e(share_url)}">\n'
        f'<meta property="og:title" content="{t}">\n'
        f'<meta property="og:description" content="{d}">\n'
        f"{image}"
        f'<meta name="twitter:card" content="{card}">\n'
        f'<meta name="twitter:title" content="{t}">\n'
        f'<meta name="twitter:description" content="{d}">\n'
        "</head>\n"
        "<body>\n"
        f"<h1>{t}</h1>\n"
        f"<p>{d}</p>\n"
        f'<p><a href="{_e(app_url)}">Open in DROP</a></p>\n'
        "</body>\n"
        "</html>\n"
    )


def redirect_page(app_url: str) -> str:
    """The 302's body, for a client that doesn't follow it."""
    return _small_page("DROP", "Opening DROP…", app_url, "Open in DROP")


def not_found_page(home_url: str) -> str:
    return _small_page("Drop not found · DROP", "This drop isn't available.", home_url, "Open DROP")


def _small_page(head: str, line: str, href: str, link: str) -> str:
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="robots" content="noindex">\n'
        f"<title>{_e(head)}</title>\n"
        "</head>\n"
        "<body>\n"
        f"<p>{_e(line)}</p>\n"
        f'<p><a href="{_e(href)}">{_e(link)}</a></p>\n'
        "</body>\n"
        "</html>\n"
    )


def _https_url(url: str) -> bool:
    """An absolute https URL with a host, and no space or control character to break a tag with."""
    if len(url) > IMAGE_URL_MAX or any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in url):
        return False
    parts = urlsplit(url)
    return parts.scheme == "https" and bool(parts.netloc)


def _e(value: str) -> str:
    return html.escape(value, quote=True)
