"""B12: the PII scan every load, chaos and ingress run ends with (`tests/_logscan.py`)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests._logscan import Hit, Known, scan, scan_text, spellings

TOKEN = "eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlLXBhcnQ"
REFRESH = "q3Vx_9fJ2kLmNoPqRsTuVwXyZ012345"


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


@pytest.mark.parametrize(
    "text",
    [
        f"oops {REFRESH} leaked",
        f"token={REFRESH}.",  # followed by a dot (the old whole-word match missed it)
        f"{REFRESH}+more",  # glued to a "+"
        f"cut short: {REFRESH[:20]}",
        f"x{REFRESH}",  # glued to other token characters
    ],
)
def test_the_runs_own_secrets_are_found_however_written(text: str) -> None:
    assert scan_text(text, known=Known.of([REFRESH])) == ["secret"]


def test_a_leak_from_the_middle_or_the_end_is_found() -> None:
    """B12 security re-review L6: any 31 characters of a part contain one of its indexed windows."""
    token = "Ab3_" * 16  # 64 characters, one part
    known = Known.of([token])
    assert scan_text(f"mid {token[20:51]} leak", known=known) == ["secret"]
    assert scan_text(f"tail {token[-16:]}", known=known) == ["secret"]
    assert scan_text(f"short {token[20:35]}", known=known) == []  # 15 characters: below the window


def test_a_jwt_is_found_by_each_of_its_segments() -> None:
    known = Known.of([TOKEN])
    for segment in TOKEN.split("."):
        assert "secret" in scan_text(f"part: {segment}", known=known)


def test_unrelated_text_is_not_a_secret() -> None:
    assert scan_text("nothing here, q3Vx_ and 0123456789abcdef0", known=Known.of([REFRESH])) == []


def test_the_runs_phone_numbers_in_every_spelling() -> None:
    known = Known.of(phones=["251970000001"])
    for text in ('{"n": 970000001}', "msisdn=0970000001", "+251970000001", "id 251970000001."):
        assert "msisdn" in scan_text(text, known=known), text
    assert scan_text('{"seq": 970000002, "n": 1970000001}', known=known) == []


def test_spellings() -> None:
    expected = {"251970000001", "0970000001", "970000001"}
    for number in ("251970000001", "+251970000001", "00251970000001", "0970000001"):
        assert spellings(number) == expected


def test_scan_names_file_line_and_kind_never_the_text(tmp_path: Path) -> None:
    log = tmp_path / "api.log"
    log.write_text('{"ok": 1}\n{"msisdn": "+251912345678"}\n', encoding="utf-8")
    hits = scan([log])
    assert hits == [Hit(log, 2, "msisdn")]
    assert "251912345678" not in str(hits[0])


def test_a_missing_or_empty_log_is_a_hit(tmp_path: Path) -> None:
    empty = tmp_path / "empty.log"
    empty.write_text("\n", encoding="utf-8")
    missing = tmp_path / "missing.log"
    assert scan([empty, missing]) == [Hit(empty, 0, "empty"), Hit(missing, 0, "missing")]


def test_a_quiet_file_may_be_empty_but_must_exist(tmp_path: Path) -> None:
    out = tmp_path / "client.out"
    out.write_text("", encoding="utf-8")
    assert scan([], quiet=[out]) == []
    assert scan([], quiet=[tmp_path / "gone.out"]) == [Hit(tmp_path / "gone.out", 0, "missing")]
