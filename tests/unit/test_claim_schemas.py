"""B23d: `POST /awards/{dropId}/claim`'s body (`ClaimIn`): the typed recipient name follows `CLAIM_NAME_RULE`
(the rule `GET /config` serves), explicit null is refused, the request hash covers only what was sent, and the
model never prints the phone or the name (rule 11). B23c: the photo consent's body (`PhotoConsentIn`) and the
call desk's `publicPhotoUrl` (only with DELIVERED, never the proof's, a path on DROP's media host)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.core.text_rules import CLAIM_NAME_RULE
from app.modules.claims.schemas import (
    ClaimIn,
    ClaimPatchIn,
    PhotoConsentIn,
    public_photo_problem,
    same_photo,
)

PHONE = "+251911223344"


@pytest.mark.parametrize(
    "name",
    ["Abebe Kebede", "ሰላም ገብሬ", "Mary-Jane O'Neil", "Abe", "A. B. Chala", "Abebe ከበደ", "a" * 60],
)
def test_recipient_name_rule_allows(name: str) -> None:
    body = ClaimIn.model_validate({"contactPhone": PHONE, "recipientName": name})
    assert body.recipient_name == name and CLAIM_NAME_RULE.matches(name)


@pytest.mark.parametrize(
    "name",
    [
        "Ab",  # too short
        "a" * 61,  # too long
        " Abebe",  # starts with a space
        "-Abebe",
        "Abebe 0911223344",  # digits: a phone number never rides in a name
        "Abebe@mail.et",
        "Абебе",  # another script
        "Abebe\nKebede",
        "Abebe​Kebede",  # a zero-width space
        "Abebe ፩፪",  # Ethiopic numerals: no digits in any script
        "Abebe １２",  # full-width digits
        "Abebe‮Kebede",  # a right-to-left override
        "Abebe Kebede",  # a no-break space
        "",
    ],
)
def test_recipient_name_rule_refuses(name: str) -> None:
    with pytest.raises(ValidationError) as caught:
        ClaimIn.model_validate({"contactPhone": PHONE, "recipientName": name})
    message = caught.value.errors(include_input=False)[0]["msg"]
    assert name == "" or name not in message  # the message never repeats the name


@pytest.mark.parametrize("value", [None, 7, ["Abebe"], {"n": "Abebe"}])
def test_recipient_name_null_or_not_a_string_is_refused(value: Any) -> None:
    with pytest.raises(ValidationError):
        ClaimIn.model_validate({"contactPhone": PHONE, "recipientName": value})


def test_recipient_name_snake_case_is_unknown() -> None:
    with pytest.raises(ValidationError):
        ClaimIn.model_validate({"contactPhone": PHONE, "recipient_name": "Abebe Kebede"})


def test_the_hash_covers_what_was_sent() -> None:
    """A body without the name hashes as before B23d (B10's stored keys still replay)."""
    assert ClaimIn.model_validate({"contactPhone": PHONE}).hashed() == {"contactPhone": PHONE}
    named = ClaimIn.model_validate({"contactPhone": PHONE, "recipientName": "Abebe Kebede"})
    assert named.hashed() == {"contactPhone": PHONE, "recipientName": "Abebe Kebede"}


def test_the_body_never_prints_the_phone_or_the_name() -> None:
    body = ClaimIn.model_validate({"contactPhone": PHONE, "recipientName": "Abebe Kebede"})
    for text in (repr(body), str(body)):
        assert "Abebe" not in text and "911223344" not in text
    assert repr(body) == "ClaimIn(name_sent=True)"


def test_a_name_that_looks_like_a_host_is_allowed() -> None:
    """Security-privacy NIT 1, recorded: the rule lets `www.example.com` through (letters and dots). Only the
    winner and the call desk see the name; a server-only refusal is a follow-up (the report's §7)."""
    body = ClaimIn.model_validate({"contactPhone": PHONE, "recipientName": "www.example.com"})
    assert body.recipient_name == "www.example.com"


# ---------------------------------------------------------------- B23c: the photo consent, `publicPhotoUrl`
MEDIA = "media.drop.et"
PROOF = {"photoUrl": "https://media.drop.et/proof/0190c5a0.jpg", "idChecked": True}
PUBLIC = "https://media.drop.et/public/0190c5a0.jpg"


@pytest.mark.parametrize("show", [True, False])
def test_photo_consent_body_takes_a_boolean(show: bool) -> None:
    assert PhotoConsentIn.model_validate({"show": show}).show is show


@pytest.mark.parametrize(
    "body",
    [{}, {"show": None}, {"show": 1}, {"show": "true"}, {"show": True, "other": 1}, {"Show": True}],
)
def test_photo_consent_body_is_exact(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        PhotoConsentIn.model_validate(body)


def test_public_photo_comes_with_delivered() -> None:
    body = ClaimPatchIn.model_validate({"status": "DELIVERED", "proof": PROOF, "publicPhotoUrl": PUBLIC})
    assert body.command().public_photo_url == PUBLIC
    assert body.hashed()["publicPhotoUrl"] == PUBLIC


def test_public_photo_is_optional_and_left_out_of_the_hash_when_not_sent() -> None:
    """A key stored before 0.13.30 hashes its request as it did (every field, nulls included, no new one)."""
    body = ClaimPatchIn.model_validate({"status": "DELIVERED", "proof": PROOF})
    assert body.command().public_photo_url is None
    assert body.hashed() == {
        "status": "DELIVERED",
        "agreedSlot": None,
        "proof": PROOF,
        "reason": None,
    }


@pytest.mark.parametrize(
    "body",
    [
        {"status": "OUT_FOR_DELIVERY", "publicPhotoUrl": PUBLIC},
        {"status": "FORFEITED", "reason": "never answered", "publicPhotoUrl": PUBLIC},
        {"status": "DELIVERED", "proof": PROOF, "publicPhotoUrl": None},
        {"status": "DELIVERED", "proof": PROOF, "publicPhotoUrl": "http://media.drop.et/p.jpg"},
        {"status": "DELIVERED", "proof": PROOF, "publicPhotoUrl": "https://media.drop.et/a b.jpg"},
        {"status": "DELIVERED", "proof": PROOF, "publicPhotoUrl": "https://media.drop.et/" + "a" * 480},
        {"status": "DELIVERED", "proof": PROOF, "publicPhotoUrl": PROOF["photoUrl"]},  # the ID check's photo
        {"status": "DELIVERED", "proof": PROOF, "publicPhotoUrl": "https://MEDIA.drop.et/proof/0190c5a0.jpg"},
        {
            "status": "DELIVERED",
            "proof": PROOF,
            "publicPhotoUrl": "https://media.drop.et:443/proof/0190c5a0.jpg",
        },
        {
            "status": "DELIVERED",
            "proof": PROOF,
            "publicPhotoUrl": "https://media.drop.et/proof/0190c5a0%2Ejpg",
        },
        {
            "status": "DELIVERED",
            "proof": PROOF,
            "publicPhotoUrl": "https://media.drop.et/proof/0190c5a0.jpg#x",
        },
    ],
)
def test_public_photo_rules_in_the_body(body: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ClaimPatchIn.model_validate(body)


@pytest.mark.parametrize(
    ("url", "problem"),
    [
        (PUBLIC, None),
        ("https://media.drop.et/a/b/c-1.webp", None),
        ("https://cdn.example.com/p.jpg", "media host"),
        ("https://media.drop.et.evil.com/p.jpg", "media host"),
        ("https://Media.drop.et/p.jpg", "media host"),  # exactly the setting's spelling
        ("https://media.drop.et:8443/p.jpg", "media host"),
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
        ("https://media.drop.et/a/%2E%2E/proof/p.jpg", "plain path"),
        ("https://media.drop.et/a/p.jpg/", "plain path"),
        ("https://media.drop.et/a\\p.jpg", "plain path"),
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
        ("https://media.drop.et/p.jpg", "https://media.drop.et/q.jpg", False),
        ("https://media.drop.et/p.jpg", "https://cdn.drop.et/p.jpg", False),
    ],
)
def test_same_photo(first: str, second: str, same: bool) -> None:
    assert same_photo(first, second) is same
