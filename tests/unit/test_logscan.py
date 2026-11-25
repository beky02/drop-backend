"""B12: the PII scan every load, chaos and ingress run ends with (`tests/_logscan.py`)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests._logscan import Hit, scan, scan_text

TOKEN = "eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlLXBhcnQ"


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ('{"event": "x", "who": "+251912345678"}', "msisdn"),
        ("call 0911 23 45 67 now", "msisdn"),
        ("uvicorn: GET /v1/x?phone=00251912345678", "msisdn"),
        (f"Authorization: Bearer {TOKEN}", "jwt"),
        ('{"authCode": "test-251912345678"}', "auth_code"),
        ("GET /v1/live?ticket=Zx9_aaaaaaaaaaaaaaaaaaaaaaaaaaaaa HTTP/1.1", "ticket"),
    ],
)
def test_finds_each_kind(text: str, kind: str) -> None:
    assert kind in scan_text(text)


@pytest.mark.parametrize(
    "text",
    [
        '{"event": "bids.accepted", "drop_id": "01a21162-d641-758e-b9f3-64bb607dde10", "seq": 912345678}',
        '{"tx_ms": 1.0912345678, "hold_ms": 5.0712345678}',  # timings, not phone numbers
        "GET /v1/live?ticket=[REDACTED] HTTP/1.1",
        '{"phone_mask": "+251 9•• ••• •42"}',
    ],
)
def test_clean_lines_pass(text: str) -> None:
    assert scan_text(text) == []


def test_the_runs_own_secrets_are_found_anywhere() -> None:
    refresh = "q3Vx_9fJ2kLmNoPqRsTuVwXyZ012345"
    assert scan_text(f"oops {refresh} leaked", secrets=frozenset({refresh})) == ["secret"]
    assert scan_text("nothing here", secrets=frozenset({refresh})) == []


def test_scan_names_file_line_and_kind_never_the_text(tmp_path: Path) -> None:
    log = tmp_path / "api.log"
    log.write_text('{"ok": 1}\n{"msisdn": "+251912345678"}\n', encoding="utf-8")
    hits = scan([log, tmp_path / "missing.log"])
    assert hits == [Hit(log, 2, "msisdn")]
    assert "251912345678" not in str(hits[0])
