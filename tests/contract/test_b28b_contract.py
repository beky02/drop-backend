"""B28b (contract 0.13.42, criterion 3): the contract says the API caps request bodies itself, at the numbers
the app uses (`PUBLIC_MAX_BODY_BYTES`, `ADMIN_MAX_BODY_BYTES`, the default and, in staging and production, the
only value), and how its 413 differs from the ingress's. The webhook keeps its own rule. Fast: the contract
files only."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.shared.config import ADMIN_MAX_BODY_BYTES, PUBLIC_MAX_BODY_BYTES

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"


def _flat(text: str) -> str:
    return " ".join(text.split())


def _entry(version: str) -> str:
    text = (CONTRACTS / "CHANGELOG.md").read_text(encoding="utf-8")
    found = re.search(rf"^## {re.escape(version)} .*?(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    assert found is not None, version
    return _flat(found.group())


def test_the_ingress_paragraph_names_the_apis_own_cap(contract_full: dict[str, Any]) -> None:
    info = _flat(contract_full["info"]["description"])
    public, admin = PUBLIC_MAX_BODY_BYTES, ADMIN_MAX_BODY_BYTES
    assert (public, admin) == (16 * 1024, 128 * 1024)
    said = (
        "- Body size (0.13.42): The API caps request bodies itself as well, at the same numbers, wherever it "
        f"runs: a body over 16 KiB ({public:,} bytes), or over 128 KiB ({admin:,}) on the admin endpoints, "
        "is answered 413 `VALIDATION` before the token, the Idempotency-Key or the body is checked, so "
        "nothing was changed. This holds on any path the API's own 404 rules let through, served or not"
    )
    assert said in info
    assert (
        "413 `VALIDATION` for a body over 16 KiB (8 KiB on the webhook, 128 KiB on the admin ingress)" in info
    )
    assert "unlike the ingress's it carries a `detail`, `X-Request-ID`, `X-Server-Time`" in info
    assert "The API closes its connection after the answer (`Connection: close`; a proxy in front" in info
    assert (
        "The payment webhook keeps its own rule (see its operation: over its size limit, 8 KiB by default"
        in info
    )
    assert (
        "digits. A body over the size cap gets 413 first: see Body size. An empty body" in info
    )  # Conventions
    assert (
        "and after its guards' 404s (the rules above) and a preflight, which it gives without reading" in info
    )
    assert "A client still sending a large body may see the connection reset instead of the 413" in info


def test_the_webhook_keeps_its_400(contract_full: dict[str, Any]) -> None:
    webhook = _flat(contract_full["paths"]["/webhooks/telebirr/payment"]["post"]["description"])
    assert "within the size limit (8 KiB by default; a larger body is never verified)" in webhook
    assert "it is answered 400" in webhook
    assert "The API's own 16 KiB body cap doesn't apply to this operation." in webhook
    assert "differs only in case after `/v1/webhooks/` gets the API's 413 first (see Body size)" in webhook


def test_the_changelog_says_what_changed() -> None:
    entry = _entry("0.13.42")
    assert "B28b" in entry and "descriptions only" in entry
    assert "A body of exactly the cap is accepted." in entry
    assert "so 400, or 429 over its rate limit, never this 413" in entry
    assert "Frontend:** nothing to build." in entry
