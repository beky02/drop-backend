"""B16a (plan §2 criterion 6): `make test-credit` (`tools/demo_credit.py`), a dev tool over the admin API.

The real routes are driven in
`tests/integration/test_admin_users_api.py::test_make_test_credit_through_the_api`. Here, its own rules: dev
and test only, whole birr, the two calls it makes, and what it prints (no number).
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from tools import demo_credit
from tools.demo_credit import REASON, DemoCreditError, credit_by_phone, etb_to_santim

PHONE = "0912345678"
USER = str(uuid.uuid4())


@pytest.mark.parametrize("env", [None, "staging", "production"])
def test_refuses_outside_dev_and_test(
    env: str | None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    if env is None:
        monkeypatch.delenv("DROP_ENV", raising=False)
    else:
        monkeypatch.setenv("DROP_ENV", env)
    monkeypatch.setenv("PHONE", PHONE)
    assert demo_credit.main(["--amount-etb", "100"]) == 2
    assert "dev/test only" in capsys.readouterr().err


def test_needs_phone_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Never a command-line argument (security-privacy NIT 2: `ps` and shell history would show it)."""
    monkeypatch.setenv("DROP_ENV", "dev")
    monkeypatch.delenv("PHONE", raising=False)
    assert demo_credit.main(["--amount-etb", "100"]) == 2
    assert "set PHONE" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        demo_credit.main(["--phone", PHONE, "--amount-etb", "100"])


def test_success_prints_no_number(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Any
) -> None:
    """Security-privacy NIT 4: `main`'s own output, from the success line to its error text."""
    monkeypatch.setenv("DROP_ENV", "dev")
    monkeypatch.setenv("PHONE", PHONE)
    monkeypatch.setenv("DROP_API_URL", "http://127.0.0.1:1")
    key = tmp_path / "admin_dev_es256.pem"
    key.write_text("unused")
    monkeypatch.setattr(demo_credit, "DEV_ADMIN_KEY", key)
    monkeypatch.setattr(demo_credit, "load_signing_key", lambda path: None)
    monkeypatch.setattr(demo_credit, "mint_admin_token", lambda signer, **claims: "tok")
    seen: list[tuple[str, str, int]] = []

    async def run(api_url: str, token: str, phone: str, amount_santim: int) -> demo_credit.Credited:
        seen.append((api_url, phone, amount_santim))
        return demo_credit.Credited(USER, "Selam_42", 150_050)

    monkeypatch.setattr(demo_credit, "_run", run)
    assert demo_credit.main(["--amount-etb", "500"]) == 0
    out = capsys.readouterr()
    assert seen == [("http://127.0.0.1:1", PHONE, 50_000)]
    assert out.out.strip() == f"credited ETB 500.00 to Selam_42 ({USER}); balance ETB 1,500.50"
    assert "912345678" not in out.out + out.err


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (httpx.ConnectError("refused"), "can't be reached"),
        (httpx.ReadTimeout("slow"), "may have gone through"),
    ],
)
def test_transport_errors_are_plain(
    error: Exception,
    message: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Any,
) -> None:
    """Ledger-money NIT 1: a timeout may follow a booked credit, so it never says "can't be reached"."""
    monkeypatch.setenv("DROP_ENV", "dev")
    monkeypatch.setenv("PHONE", PHONE)
    key = tmp_path / "admin_dev_es256.pem"
    key.write_text("unused")
    monkeypatch.setattr(demo_credit, "DEV_ADMIN_KEY", key)
    monkeypatch.setattr(demo_credit, "load_signing_key", lambda path: None)
    monkeypatch.setattr(demo_credit, "mint_admin_token", lambda signer, **claims: "tok")

    async def run(*args: Any) -> demo_credit.Credited:
        raise error

    monkeypatch.setattr(demo_credit, "_run", run)
    assert demo_credit.main(["--amount-etb", "5"]) == 1
    assert message in capsys.readouterr().err


@pytest.mark.parametrize(("etb", "santim"), [(1, 100), (500, 50_000), (1000, 100_000)])
def test_etb_to_santim(etb: int, santim: int) -> None:
    assert etb_to_santim(etb) == santim


@pytest.mark.parametrize("etb", [0, -5, 1001])
def test_etb_out_of_range(etb: int) -> None:
    with pytest.raises(ValueError):
        etb_to_santim(etb)


def _api(answers: dict[str, tuple[int, dict[str, Any]]], seen: list[httpx.Request]) -> httpx.AsyncClient:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        status, body = answers["credit" if request.url.path.endswith("/test-credit") else "search"]
        return httpx.Response(status, json=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://api")


async def test_searches_then_credits() -> None:
    seen: list[httpx.Request] = []
    found = {
        "user": {
            "userId": USER,
            "handle": "Selam_42",
            "status": "ACTIVE",
            "createdAt": "x",
            "balanceSantim": 0,
        }
    }
    answers: dict[str, tuple[int, dict[str, Any]]] = {
        "search": (200, found),
        "credit": (200, {"entryId": str(uuid.uuid4()), "balanceAfterSantim": 50_000}),
    }
    async with _api(answers, seen) as client:
        done = await credit_by_phone(client, "tok", PHONE, 50_000)
    assert (done.user_id, done.handle, done.balance_after_santim) == (USER, "Selam_42", 50_000)
    search, credit = seen
    assert search.url.path == "/v1/admin/users/search" and PHONE not in str(search.url)
    assert json.loads(search.content) == {"phone": PHONE, "reason": REASON}
    assert credit.url.path == f"/v1/admin/users/{USER}/test-credit"
    assert json.loads(credit.content) == {"amountSantim": 50_000, "reason": REASON}
    assert uuid.UUID(credit.headers["Idempotency-Key"]).version == 4
    assert search.headers["Authorization"] == credit.headers["Authorization"] == "Bearer tok"


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ({"search": (200, {"user": None})}, "no account holds that number"),
        ({"search": (403, {"code": "FORBIDDEN"})}, "the search answered 403 FORBIDDEN"),
        ({"search": (422, {"code": "VALIDATION", "reason": "PHONE_INVALID"})}, "the search answered 422"),
        (
            {
                "search": (200, {"user": {"userId": USER, "handle": "Abebe"}}),
                "credit": (409, {"code": "BALANCE_CAP"}),
            },
            "balance cap",
        ),
        (
            {
                "search": (200, {"user": {"userId": USER, "handle": "Abebe"}}),
                "credit": (409, {"code": "FLAG_OFF"}),
            },
            "allows no demo money",
        ),
    ],
)
async def test_refusals_are_plain_and_hold_no_number(
    answers: dict[str, tuple[int, dict[str, Any]]], message: str
) -> None:
    async with _api(answers, []) as client:
        with pytest.raises(DemoCreditError) as refused:
            await credit_by_phone(client, "tok", PHONE, 10_000)
    assert message in str(refused.value) and "912345678" not in str(refused.value)
