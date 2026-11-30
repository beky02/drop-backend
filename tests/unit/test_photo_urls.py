"""B23c: `app.shared.photo_urls`, the rules on the call desk's `publicPhotoUrl`. `public_photo_problem`: a
plain path on DROP's media host, exactly (security review M2: an allow-list, no `%`). `same_photo`: the public
photo is never an ID check's, however either is spelled (security review M1, M2: it errs towards "same")."""

from __future__ import annotations

import pytest

from app.shared.photo_urls import public_photo_problem, same_photo

MEDIA = "media.drop.et"
PUBLIC = "https://media.drop.et/public/0190c5a0.jpg"


@pytest.mark.parametrize(
    ("url", "problem"),
    [
        (PUBLIC, None),
        ("https://media.drop.et/a/b/c-1_2~x.webp", None),
        ("https://media.drop.et/p", None),
        ("https://cdn.example.com/p.jpg", "media host"),
        ("https://media.drop.et.evil.com/p.jpg", "media host"),
        ("https://Media.drop.et/p.jpg", "media host"),  # exactly the setting's spelling
        ("https://media.drop.et./p.jpg", "media host"),
        ("https://media.drop.et:8443/p.jpg", "media host"),
        ("https://media.drop.et:443/p.jpg", "media host"),
        ("https://media.drop.et\\@evil.com/p.jpg", "user info"),
        ("https://user@media.drop.et/p.jpg", "user info"),
        ("https://media.drop.et@evil.com/p.jpg", "user info"),
        ("https://media.drop.et/p.jpg?x=1", "query"),
        ("https://media.drop.et/p.jpg?", "query"),
        ("https://media.drop.et/p.jpg#frag", "fragment"),
        ("https://media.drop.et", "path"),
        ("https://media.drop.et/", "path"),
        ("https://media.drop.et/ፎቶ.jpg", "ASCII"),
        ("https://media.drop.et/p\x00.jpg", "ASCII"),
        ("https://media.drop.et/p\x7f.jpg", "ASCII"),
        ("https://media.drop.et/a//p.jpg", "plain path"),
        ("https://media.drop.et/a/./p.jpg", "plain path"),
        ("https://media.drop.et/a/../proof/p.jpg", "plain path"),
        ("https://media.drop.et/.hidden.jpg", "plain path"),
        ("https://media.drop.et/a/p.jpg/", "plain path"),
        ("https://media.drop.et/a\\p.jpg", "plain path"),
        ("https://media.drop.et/a/%2E%2E/proof/p.jpg", "plain path"),  # no percent-encoding at all
        ("https://media.drop.et/a/%252e%252e/proof/p.jpg", "plain path"),
        ("https://media.drop.et/a%5Cp.jpg", "plain path"),
        ("https://media.drop.et/a%00.jpg", "plain path"),
        ("https://media.drop.et/a;v=1/p.jpg", "plain path"),
    ],
)
def test_public_photo_problem(url: str, problem: str | None) -> None:
    found = public_photo_problem(url, MEDIA)
    assert (found is None) if problem is None else (found is not None and problem in found), found


def test_public_photo_problem_with_a_port() -> None:
    assert public_photo_problem("https://localhost:3000/p.jpg", "localhost:3000") is None
    assert public_photo_problem("https://localhost/p.jpg", "localhost:3000") is not None


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("https://media.drop.et/p.jpg", "https://media.drop.et/p.jpg", True),
        ("https://media.drop.et/p.jpg", "https://MEDIA.drop.et:443/p.jpg", True),
        ("https://media.drop.et/p.jpg", "https://media.drop.et/%70.jpg", True),
        ("https://media.drop.et/p.jpg", "https://media.drop.et/p.jpg#x", True),
        ("https://media.drop.et/p.jpg", "https://media.drop.et/P.JPG", True),  # a server may ignore case
        ("https://media.drop.et/p.jpg", "https://media.drop.et/p.jpg?X-Amz-Signature=1", True),  # signed
        ("https://media.drop.et/a/p.jpg", "https://media.drop.et/a//b/../p.jpg", True),
        ("https://media.drop.et/a/p.jpg", "https://staff@media.drop.et/a/%2e/p.jpg", True),
        ("https://m.et/proofs/p.jpg", "https://m.et/pub/%252e%252e/proofs/p.jpg", True),  # decoded twice
        ("https://m.et/proofs/p.jpg", "https://m.et/pub/%2525252e%2525252e/proofs/p.jpg", True),
        ("https://m.et/a\\p.jpg", "https://m.et/a/p.jpg", True),  # a backslash read as a slash
        ("https://m.et/a%5Cp.jpg", "https://m.et/a/p.jpg", True),
        ("https://media.drop.et/p.jpg", "https://media.drop.et/q.jpg", False),
        ("https://media.drop.et/p.jpg", "https://cdn.drop.et/p.jpg", False),
    ],
)
def test_same_photo(first: str, second: str, same: bool) -> None:
    assert same_photo(first, second) is same
    assert same_photo(second, first) is same


def test_same_photo_stops_decoding() -> None:
    """Decoding stops after a bound (an attacker's `%25…` chain): past it the key keeps the `%`, and the
    paths differ, so it is refused or kept apart, never a crash."""
    deep = "https://m.et/" + "%25" * 10 + "2e.jpg"
    assert same_photo(deep, deep) is True
    assert same_photo(deep, "https://m.et/..jpg") is False
