"""B23c (contract 0.13.30): the rules on the call desk's publishable delivery photo URL (`PATCH /admin/claims/
{dropId}` `publicPhotoUrl`), pure string functions shared by the claims schema and service.

- `public_photo_problem(url, media_host)`: a plain path on DROP's media host (`MEDIA_HOST`), or why not.
- `same_photo(a, b)`: two URLs that may name the same object however they are spelled (security review M1,
  M2): the public photo is never an ID check's (`proof.photoUrl`). It errs towards "same": a false "same" only
  refuses a photo, a false "different" would publish an ID check.

Nothing here fetches a URL (B23f re-checks the host and the path when it fetches, and the object by content).
"""

from __future__ import annotations

import posixpath
import re
from typing import Final
from urllib.parse import unquote, urlsplit

PHOTO_URL_MAX: Final = 500
# B23c (security review M2): the public photo's path is an allow-list, no `%` at all (the uploader mints the
# keys): segments of letters, digits and `_ ~ - .`, none empty and none starting with `.` (so no `.` or `..`)
_PLAIN_PATH: Final = re.compile(r"(/[A-Za-z0-9_~-][A-Za-z0-9._~-]*)+")


def _object_key(url: str) -> tuple[str, str]:
    """The object an https URL names, as loosely as a server might read it: the host without user info, in
    lower case, without `:443`; the path percent-decoded until it stops changing, a backslash read as `/` (as
    browsers do), its `//`, `.` and `..` resolved, in lower case. The query and the fragment are left out (a
    signed URL's query names the same object)."""
    parts = urlsplit(url)
    host = parts.netloc.rsplit("@", 1)[-1].lower().removesuffix(":443")
    path = parts.path
    for _ in range(5):  # `%252e` → `%2e` → `.`: a server may decode more than once
        decoded = unquote(path)
        if decoded == path:
            break
        path = decoded
    path = posixpath.normpath(re.sub("/+", "/", "/" + path.replace("\\", "/")))
    return host, path.lower()


def same_photo(first: str, second: str) -> bool:
    """B23c: the public photo is never the proof's. True when two URLs may name the same object however they
    are spelled (`_object_key`): a false "same" only refuses a photo; a false "different" would publish the ID
    check's."""
    return _object_key(first) == _object_key(second)


def public_photo_problem(url: str, media_host: str) -> str | None:
    """B23c: why `publicPhotoUrl` can't be taken, or None. A plain path on DROP's media host (`MEDIA_HOST`:
    the host and port exactly, as the setting spells them, lower case), printable ASCII only, without user
    info, a query or a fragment; the path an allow-list (`_PLAIN_PATH`: no `%`, backslash, `;`, or empty, `.`
    or `..` segment). The schema already checked https, the length and no whitespace."""
    if any(not 0x21 <= ord(c) <= 0x7E for c in url):
        return "publicPhotoUrl must be printable ASCII (percent-encode anything else)"
    if "?" in url or "#" in url:
        return "publicPhotoUrl must have no query or fragment"
    parts = urlsplit(url)
    if "@" in parts.netloc:
        return "publicPhotoUrl must have no user info"
    if parts.netloc != media_host:
        return "publicPhotoUrl must be on DROP's media host"
    if parts.path in ("", "/"):
        return "publicPhotoUrl must name a photo (a path) on DROP's media host"
    if not _PLAIN_PATH.fullmatch(parts.path):
        return (
            "publicPhotoUrl must be a plain path: segments of letters, digits and _ ~ - . (none empty or "
            "starting with a dot; no percent-encoding)"
        )
    return None
