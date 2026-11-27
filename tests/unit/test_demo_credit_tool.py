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
    assert demo_credit.main(["--phone", PHONE, "--amount-etb", "100"]) == 2
    assert "dev/test only" in capsys.readouterr().err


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
