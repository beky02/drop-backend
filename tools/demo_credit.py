"""Dev/test only: add demo money to the account holding a number, through the admin API (B16a).

    make test-credit PHONE=0912345678 AMOUNT=500     # ETB 500 (whole birr) to that account
    PHONE=0912345678 uv run python -m tools.demo_credit --amount-etb 500 [--api-url http://localhost:8000]

The number comes from the `PHONE` environment variable, never the command line (`ps` would show it); the API
from `--api-url`, else `DROP_API_URL`, else `http://localhost:8000`.

Refuses unless `DROP_ENV` is dev or test. It mints a 15-minute OPS token with the dev admin key (`make keys`,
as `make admin-token` does), finds the account with `POST /v1/admin/users/search`, then credits it with
`POST /v1/admin/users/{userId}/test-credit` under a fresh Idempotency-Key. So the credit is audited, capped
and idempotent like any admin's, and only `modules/wallet` writes the ledger. The API must be running
(`make dev`).

It prints the user id, the handle and the new balance, never the number. No account holding the number, the
cap (an account fresh from sign-up already holds ETB 1,000) or any other refusal → exit 1, in plain words.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import httpx

from tools.admin_token import DEV_ADMIN_KEY, load_signing_key, mint_admin_token

REASON: Final = "dev tool: make test-credit"  # audited: no personal data
SANTIM_PER_ETB: Final = 100
MAX_ETB: Final = 1000  # the contract's amountSantim 100..100000
DEFAULT_API_URL: Final = "http://localhost:8000"


class DemoCreditError(Exception):
    """A refusal the tool explains in plain words (never with the number)."""


@dataclass(frozen=True, slots=True)
class Credited:
    user_id: str
    handle: str
    balance_after_santim: int


def etb_to_santim(amount_etb: int) -> int:
    """Whole birr, 1..1,000 (the admin credit's range) → santim."""
    if type(amount_etb) is not int or not 1 <= amount_etb <= MAX_ETB:
        raise ValueError(f"AMOUNT must be whole birr between 1 and {MAX_ETB}")
    return amount_etb * SANTIM_PER_ETB


def _refusal(step: str, resp: httpx.Response) -> DemoCreditError:
    """The problem's code only: never its body (it holds nothing personal, but the tool repeats nothing)."""
    try:
        code = resp.json().get("code")
    except ValueError:
        code = None
    if code == "BALANCE_CAP":
        return DemoCreditError("that would pass the ETB 1,000 balance cap (a new account is already at it)")
    if code == "FLAG_OFF":
        return DemoCreditError("this deployment allows no demo money")
    return DemoCreditError(f"the {step} answered {resp.status_code}" + (f" {code}" if code else ""))


async def credit_by_phone(client: httpx.AsyncClient, token: str, phone: str, amount_santim: int) -> Credited:
    """Search, then credit, as the admin `token` belongs to. `client` is based at the API (the paths add
    `/v1`)."""
    auth = {"Authorization": f"Bearer {token}"}
    found = await client.post("/v1/admin/users/search", json={"phone": phone, "reason": REASON}, headers=auth)
    if found.status_code != 200:
        raise _refusal("search", found)
    user = found.json()["user"]
    if user is None:
        raise DemoCreditError("no account holds that number")
    credited = await client.post(
        f"/v1/admin/users/{user['userId']}/test-credit",
        json={"amountSantim": amount_santim, "reason": REASON},
        headers={**auth, "Idempotency-Key": str(uuid.uuid4())},
    )
    if credited.status_code != 200:
        raise _refusal("credit", credited)
    return Credited(str(user["userId"]), str(user["handle"]), int(credited.json()["balanceAfterSantim"]))


async def _run(api_url: str, token: str, phone: str, amount_santim: int) -> Credited:
    async with httpx.AsyncClient(base_url=api_url, timeout=10.0) as client:
        return await credit_by_phone(client, token, phone, amount_santim)


def _etb(santim: int) -> str:
    return f"ETB {santim // SANTIM_PER_ETB:,}.{santim % SANTIM_PER_ETB:02d}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--amount-etb", type=int, required=True, help=f"whole birr, 1..{MAX_ETB}")
    parser.add_argument("--api-url", default=os.environ.get("DROP_API_URL", DEFAULT_API_URL))
    args = parser.parse_args(argv)
    phone = os.environ.get("PHONE", "")
    env = os.environ.get("DROP_ENV")
    if env not in ("dev", "test"):
        print(f"test-credit is dev/test only (DROP_ENV={env!r})", file=sys.stderr)
        return 2
    try:
        amount_santim = etb_to_santim(args.amount_etb)
    except ValueError as exc:
        print(f"test-credit: {exc}", file=sys.stderr)
        return 2
    if not phone:
        print(
            "test-credit: set PHONE to the account's number (make test-credit PHONE=… AMOUNT=…)",
            file=sys.stderr,
        )
        return 2
    if not DEV_ADMIN_KEY.is_file():
        print("test-credit: no dev admin key (run `make keys`)", file=sys.stderr)
        return 2
    from app.shared.config import get_settings

    settings = get_settings()
    token = mint_admin_token(
        load_signing_key(DEV_ADMIN_KEY),
        role="OPS",
        issuer=settings.admin_jwt_issuer,
        audience=settings.admin_jwt_audience,
    )
    try:
        done = asyncio.run(_run(args.api_url, token, phone, amount_santim))
    except DemoCreditError as exc:
        print(f"test-credit: {exc}", file=sys.stderr)
        return 1
    except httpx.ConnectError:
        print(f"test-credit: the API at {args.api_url} can't be reached (`make dev`)", file=sys.stderr)
        return 1
    except httpx.HTTPError:  # e.g. a timeout after the server booked it: a re-run would credit again
        print(
            "test-credit: no answer from the API; the credit may have gone through, so check the balance "
            "(the admin search shows it) before running again",
            file=sys.stderr,
        )
        return 1
    balance = _etb(done.balance_after_santim)
    print(f"credited {_etb(amount_santim)} to {done.handle} ({done.user_id}); balance {balance}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
