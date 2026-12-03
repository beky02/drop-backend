"""Render staging: a product and drops for team testing, from the worker's Shell (tools.staging_drops).

    python -m tools.staging_drops product --name "Galaxy A17" --cost-etb 33000 --image https://…/a17.webp
    read -rs TOKEN && export TOKEN      # paste a token from `make staging-admin-token ROLE=OPS` on the laptop
    python -m tools.staging_drops drop --product <id from above> --start-in 20
    python -m tools.staging_drops list

- `product` adds one product to DROP's catalogue as the database's owner (the migrator: the worker's Shell has
  its credentials). B29's `POST /v1/admin/products` does the same through the admin API (from Postman: the
  runbook's "From Postman"). Staging only: it refuses unless `DROP_ENV` and the
  database's `deployment.env` are both `staging`. Prints the product's id.
- `drop` creates a drop through the admin API on the worker's loopback (`127.0.0.1:8002`), so the
  guardrails, the audit log and the idempotency keys apply as for any admin, then publishes it. Default terms
  (`GET /config` `defaultDrop`: ETB 10 entry, the ETB 2–40 ladder, the five phases); `--start-in` minutes
  from now (at least 20: the server wants 15, B25a). Registration opens at once. The drop starts at its time
  however many joined (no funding gate since B25a; `--min-registrations` is stored, as admin create still
  asks for it until B25c, and decides nothing). The admin token comes from `TOKEN` (an OPS or ADMIN token):
  never on the command line, never printed.
- `list` shows the drops the admin API knows.

Prints ids, codes, times and statuses only: no token, URL credential or personal data.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final

ADMIN_API: Final = "http://127.0.0.1:8002"  # the worker's loopback admin surface (render_launch.ADMIN_PORT)
MIN_START_IN: Final = 20  # minutes; the server refuses a start less than 15 minutes away (B25a)
CONDITIONS: Final = ("NEW", "USED", "REFURBISHED")
CATEGORIES: Final = ("PHONE", "TV", "APPLIANCE", "AIRTIME", "OTHER")
MAX_COST_ETB: Final = 10_000_000


class StagingError(RuntimeError):
    """A refusal, printed as is (it names no secret)."""


def _say(message: str) -> None:
    print(f"staging_drops: {message}", flush=True)


def _require_staging(environ: Mapping[str, str]) -> None:
    if environ.get("DROP_ENV") != "staging":
        raise StagingError(f"staging only (DROP_ENV={environ.get('DROP_ENV')!r})")


def product_row(
    *, name: str, cost_etb: int, image: str, category: str, condition: str, product_id: uuid.UUID
) -> dict[str, Any]:
    """The `products` row (pure; the database's CHECKs hold the rest)."""
    if not 1 <= len(name.strip()) <= 120 or name != name.strip():
        raise StagingError("--name must be 1-120 characters, no leading or trailing blanks")
    if not 1 <= cost_etb <= MAX_COST_ETB:
        raise StagingError(f"--cost-etb must be a whole ETB amount, 1..{MAX_COST_ETB}")
    if not image.startswith("https://") or any(c.isspace() for c in image) or len(image) > 500:
        raise StagingError("--image must be an https URL (at most 500 characters)")
    if category not in CATEGORIES or condition not in CONDITIONS:
        raise StagingError("unknown --category or --condition")
    cost = cost_etb * 100  # integer santim
    return {
        "id": product_id,
        "name": name,
        "cost_santim": cost,
        "reference_price_santim": cost,
        "image": image,
        "category": category,
        "condition": condition,
    }


_INSERT_PRODUCT: Final = (
    "INSERT INTO products (id, name, specs, condition, cost_santim, reference_price_santim, "
    "reference_evidence, retailer_reference, stock, images, warranty, delivery_terms, reference_source, "
    "category) "
    "VALUES ($1, $2, '{}'::jsonb, $3, $4, $5, '{}'::jsonb, 'staging test product', 1, ARRAY[$6]::text[], "
    "'Staging test', 'Staging test: no delivery', 'Staging test', $7)"
)


async def add_product(conn: Any, row: Mapping[str, Any]) -> None:
    """As the migrator, on a database recorded as staging only. `conn` is an asyncpg connection."""
    env = await conn.fetchval("SELECT env FROM deployment")
    if env != "staging":
        raise StagingError(f"the database is recorded as {env!r}, not staging: refused")
    await conn.execute(
        _INSERT_PRODUCT,
        row["id"],
        row["name"],
        row["condition"],
        row["cost_santim"],
        row["reference_price_santim"],
        row["image"],
        row["category"],
    )


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def drop_body(
    product_id: uuid.UUID, *, start_in_min: int, min_registrations: int, now: datetime
) -> dict[str, Any]:
    """`AdminDropCreate` with the default terms (pure). Phases go without `kind` until B26c."""
    from app.core.clock import DEFAULT_PHASES
    from app.core.fees import DEFAULT_ENTRY_FEE_SANTIM, DEFAULT_LADDER_SANTIM

    if start_in_min < MIN_START_IN:
        raise StagingError(f"--start-in must be at least {MIN_START_IN} minutes (the server wants 15)")
    if not 1 <= min_registrations <= 1000:
        raise StagingError("--min-registrations must be 1..1000")
    return {
        "productId": str(product_id),
        "startAt": _iso(now + timedelta(minutes=start_in_min)),
        "registrationOpensAt": _iso(now),
        "ladderSantim": list(DEFAULT_LADDER_SANTIM),
        "entryFeeSantim": DEFAULT_ENTRY_FEE_SANTIM,
        "phases": [{"fromS": p.from_s, "resetS": p.reset_s} for p in DEFAULT_PHASES],
        "maxDurationS": 10_800,
        "minRegistrations": min_registrations,
    }


def _token(environ: Mapping[str, str]) -> str:
    token = environ.get("TOKEN", "").strip()
    if token.count(".") != 2:
        raise StagingError("set TOKEN first: `read -rs TOKEN && export TOKEN` (a staging OPS or ADMIN token)")
    return token


def _check(resp: Any, what: str) -> Any:
    if resp.status_code >= 400:
        try:
            problem = resp.json()
            detail = f"{problem.get('code')}: {problem.get('detail')} {problem.get('errors') or ''}".strip()
        except ValueError:
            detail = resp.text[:300]
        raise StagingError(f"{what} answered {resp.status_code} ({detail})")
    return resp.json()


def create_and_publish(client: Any, token: str, body: Mapping[str, Any]) -> dict[str, Any]:
    """POST /v1/admin/drops, then publish it. `client` is an httpx.Client on the admin API."""

    def headers() -> dict[str, str]:
        return {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())}

    drop: dict[str, Any] = _check(
        client.post("/v1/admin/drops", json=dict(body), headers=headers()), "create"
    )
    publish = client.post(
        f"/v1/admin/drops/{drop['id']}/publish", json={"reason": "staging test drop"}, headers=headers()
    )
    _check(publish, "publish")
    return drop


def list_drops(client: Any, token: str) -> list[dict[str, Any]]:
    rows = _check(client.get("/v1/admin/drops", headers={"Authorization": f"Bearer {token}"}), "list")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _product(args: argparse.Namespace, environ: Mapping[str, str]) -> None:
    import asyncpg

    from tools.render_launch import migrator_dsn

    row = product_row(
        name=args.name,
        cost_etb=args.cost_etb,
        image=args.image,
        category=args.category,
        condition=args.condition,
        product_id=uuid.uuid4(),
    )

    async def run() -> None:
        conn = await asyncpg.connect(migrator_dsn(environ), timeout=10)
        try:
            await add_product(conn, row)
        finally:
            await conn.close()

    asyncio.run(run())
    _say(f"product {row['id']} added ({row['name']}, ETB {args.cost_etb})")


def _drop(args: argparse.Namespace, environ: Mapping[str, str]) -> None:
    import httpx

    body = drop_body(
        uuid.UUID(args.product),
        start_in_min=args.start_in,
        min_registrations=args.min_registrations,
        now=datetime.now(UTC),
    )
    with httpx.Client(base_url=ADMIN_API, timeout=15) as client:
        drop = create_and_publish(client, _token(environ), body)
    _say(f"drop {drop['id']} (code {drop.get('code')}) published: starts {body['startAt']} UTC")


def _list(environ: Mapping[str, str]) -> None:
    import httpx

    with httpx.Client(base_url=ADMIN_API, timeout=15) as client:
        rows = list_drops(client, _token(environ))
    for row in rows:
        print(
            json.dumps({k: row.get(k) for k in ("id", "status", "productName", "startAt", "registeredCount")})
        )
    _say(f"{len(rows)} drop(s)")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="what", required=True)
    product = sub.add_parser("product", help="add a catalogue product (as the migrator)")
    product.add_argument("--name", required=True)
    product.add_argument("--cost-etb", type=int, required=True, help="the product's cost, whole ETB")
    product.add_argument("--image", required=True, help="an https image URL")
    product.add_argument("--category", default="PHONE", choices=CATEGORIES)
    product.add_argument("--condition", default="NEW", choices=CONDITIONS)
    drop = sub.add_parser("drop", help="create and publish a drop (admin API, TOKEN)")
    drop.add_argument("--product", required=True, help="the product id `product` printed")
    drop.add_argument("--start-in", type=int, default=20, help=f"minutes from now (at least {MIN_START_IN})")
    drop.add_argument(
        "--min-registrations",
        type=int,
        default=2,
        help="stored only: no funding gate since B25a (until B25c)",
    )
    sub.add_parser("list", help="the drops the admin API knows (TOKEN)")
    args = parser.parse_args(argv)
    environ = dict(os.environ)
    try:
        _require_staging(environ)
        if args.what == "product":
            _product(args, environ)
        elif args.what == "drop":
            _drop(args, environ)
        else:
            _list(environ)
    except (StagingError, ValueError) as exc:
        print(f"staging_drops: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
