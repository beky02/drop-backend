"""B11 vs the contract beyond path drift (the B05–B10 approach): every status of the public log, result, daily
root, support and report routes validates against the schema the contract declares for it, times have
milliseconds, CSV bodies have the documented columns, and the support request schema accepts and refuses the
same bodies as the code (rules the schema can't express, such as "not only spaces", are left out)."""

from __future__ import annotations

import csv
import io
import re
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import text

from app.core.limits import addis_date
from app.core.reports import addis_day_bounds
from app.modules.public_log.interface import CSV_COLUMNS, PUBLISH_DELAY, publish_daily_roots
from app.modules.reports.interface import REPORT_COLUMNS
from app.shared.db import db_now_ms
from tests._api import ApiRig
from tests._db import DbUrls
from tests._keys import KeySet
from tests._public_log import log_rig, no_winner_drop, ran_drop
from tests.contract.test_b05_responses_match_contract import _request_schema, check

pytestmark = pytest.mark.slow
MS_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z")
B11_DATES = {"acceptedAt", "closedAt", "createdAt", "publishedAt", "endedAt", "startedAt", "startAt"}
BIDS, RESULT = "/drops/{dropId}/bids", "/drops/{dropId}/result"
LOG, DAILY = "/public/drops/{dropId}/log.csv", "/public/hash/daily/{date}"
CASES, DESK = "/support/cases", "/admin/support/cases"
REPORT, ROWS, PACK = "/admin/reports/drops/{dropId}", "/admin/reports/drops", "/admin/reports/compliance"


@pytest.fixture
async def rig(clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str) -> AsyncIterator[ApiRig]:
    async with log_rig(clean_db, telebirr_keys, redis_url) as api:
        yield api


def _ms(body: Any) -> None:
    if isinstance(body, dict):
        for key, value in body.items():
            if key in B11_DATES and value is not None:
                assert isinstance(value, str) and MS_UTC.fullmatch(value), (key, value)
            _ms(value)
    elif isinstance(body, list):
        for item in body:
            _ms(item)


def _json(contract: dict[str, Any], method: str, path: str, resp: Any, seen: set[str]) -> None:
    check(contract, method, path, resp, seen)
    if resp.status_code < 300:
        _ms(resp.json())


def _csv_header(resp: Any) -> list[str]:
    assert resp.status_code == 200 and resp.headers["content-type"] == "text/csv; charset=utf-8", resp.text
    return next(csv.reader(io.StringIO(resp.text, newline="")))


async def test_b11_bodies_match_contract(rig: ApiRig, contract: dict[str, Any]) -> None:
    c, seen = rig.client, set[str]()
    ran = await ran_drop(rig, bidders=2, bids=3, entry_fee_santim=1000, show_masked_phone=True)
    nobody = await no_winner_drop(rig)
    me = ran.bidders[0]
    d = ran.drop_id

    # the public log
    _json(contract, "GET", BIDS, await c.get(f"/v1/drops/{d}/bids"), seen)
    _json(contract, "GET", BIDS, await c.get(f"/v1/drops/{d}/bids", params={"afterSeq": 1, "limit": 1}), seen)
    _json(contract, "GET", BIDS, await c.get(f"/v1/drops/{uuid.uuid4()}/bids"), seen)  # 404
    _json(contract, "GET", BIDS, await c.get(f"/v1/drops/{d}/bids", params={"limit": 0}), seen)  # 422
    # B19b: newest first, and a mix (422)
    _json(contract, "GET", BIDS, await c.get(f"/v1/drops/{d}/bids", params={"order": "desc"}), seen)
    _json(
        contract,
        "GET",
        BIDS,
        await c.get(f"/v1/drops/{d}/bids", params={"order": "desc", "beforeSeq": 3, "limit": 1}),
        seen,
    )
    _json(
        contract,
        "GET",
        BIDS,
        await c.get(f"/v1/drops/{d}/bids", params={"order": "desc", "afterSeq": 0}),
        seen,
    )  # 422
    assert _csv_header(await c.get(f"/v1/public/drops/{d}/log.csv")) == list(CSV_COLUMNS)
    _json(contract, "GET", LOG, await c.get(f"/v1/public/drops/{uuid.uuid4()}/log.csv"), seen)  # 404
    _json(contract, "GET", LOG, await c.get("/v1/public/drops/nope/log.csv"), seen)  # 422

    # the daily root
    async with rig.engine.connect() as conn:
        today = addis_date(await db_now_ms(conn))
    _json(contract, "GET", DAILY, await c.get(f"/v1/public/hash/daily/{today.isoformat()}"), seen)  # 404
    await publish_daily_roots(
        rig.engine, now=addis_day_bounds(today)[1] + PUBLISH_DELAY + timedelta(seconds=1)
    )
    _json(contract, "GET", DAILY, await c.get(f"/v1/public/hash/daily/{today.isoformat()}"), seen)
    _json(contract, "GET", DAILY, await c.get("/v1/public/hash/daily/2026-02-30"), seen)  # 422

    live = await ran_drop(rig, bidders=2, bids=1, finish=False, prefix="Liv")  # after the day is published

    # B21b: while live the bid log is its players' (401 / 403) and `log.csv` is 409
    player = {"Authorization": f"Bearer {live.bidders[0].token}"}
    stranger = {"Authorization": f"Bearer {me.token}"}  # signed in, registered in another drop only
    _json(contract, "GET", BIDS, await c.get(f"/v1/drops/{live.drop_id}/bids", headers=player), seen)
    _json(contract, "GET", BIDS, await c.get(f"/v1/drops/{live.drop_id}/bids"), seen)  # 401
    _json(contract, "GET", BIDS, await c.get(f"/v1/drops/{live.drop_id}/bids", headers=stranger), seen)  # 403
    _json(contract, "GET", LOG, await c.get(f"/v1/public/drops/{live.drop_id}/log.csv"), seen)  # 409
    async with rig.engine.begin() as conn:  # a suspended player: 403 FORBIDDEN while live
        await conn.execute(
            text("UPDATE users SET status = 'SUSPENDED' WHERE id = :u"), {"u": live.bidders[1].user_id}
        )
    suspended = {"Authorization": f"Bearer {live.bidders[1].token}"}
    _json(
        contract, "GET", BIDS, await c.get(f"/v1/drops/{live.drop_id}/bids", headers=suspended), seen
    )  # 403

    # the result
    for drop in (d, nobody):
        _json(contract, "GET", RESULT, await c.get(f"/v1/drops/{drop}/result"), seen)
    _json(
        contract,
        "GET",
        RESULT,
        await c.get(f"/v1/drops/{d}/result", headers={"Authorization": f"Bearer {me.token}"}),
        seen,
    )
    _json(
        contract,
        "GET",
        RESULT,
        await c.get(f"/v1/drops/{d}/result", headers={"Authorization": "Bearer x"}),
        seen,
    )
    _json(contract, "GET", RESULT, await c.get(f"/v1/drops/{live.drop_id}/result"), seen)  # 409
    _json(contract, "GET", RESULT, await c.get(f"/v1/drops/{uuid.uuid4()}/result"), seen)  # 404
    _json(contract, "GET", RESULT, await c.get("/v1/drops/nope/result"), seen)  # 422

    # support cases
    key = uuid.uuid4()
    for _ in range(2):  # 201 and its replay
        _json(
            contract,
            "POST",
            CASES,
            await c.post(
                "/v1/support/cases", json={"category": "BID", "message": "help"}, headers=me.headers(key)
            ),
            seen,
        )
    _json(
        contract,
        "POST",
        CASES,
        await c.post("/v1/support/cases", json={"category": "BID", "message": "x"}),
        seen,
    )  # 401
    _json(
        contract,
        "POST",
        CASES,
        await c.post("/v1/support/cases", json={"category": "BID"}, headers=me.headers()),
        seen,
    )
    for i in range(rig.settings.rate_limit_support_count):
        await c.post("/v1/support/cases", json={"category": "OTHER", "message": f"{i}"}, headers=me.headers())
    limited = await c.post(
        "/v1/support/cases", json={"category": "OTHER", "message": "more"}, headers=me.headers()
    )
    _json(contract, "POST", CASES, limited, seen)
    assert limited.status_code == 429
    _json(
        contract,
        "GET",
        DESK,
        await c.get("/v1/admin/support/cases", headers=rig.admin_headers("SUPPORT")),
        seen,
    )
    _json(contract, "GET", DESK, await c.get("/v1/admin/support/cases"), seen)  # 401
    _json(
        contract,
        "GET",
        DESK,
        await c.get("/v1/admin/support/cases", headers=rig.admin_headers("ADMIN")),
        seen,
    )
    _json(
        contract,
        "GET",
        DESK,
        await c.get("/v1/admin/support/cases", params={"cursor": "x"}, headers=rig.admin_headers("OPS")),
        seen,
    )

    # reports
    finance = rig.admin_headers("FINANCE")
    for drop in (d, nobody, live.drop_id):
        _json(contract, "GET", REPORT, await c.get(f"/v1/admin/reports/drops/{drop}", headers=finance), seen)
    _json(contract, "GET", REPORT, await c.get(f"/v1/admin/reports/drops/{d}"), seen)  # 401
    _json(
        contract,
        "GET",
        REPORT,
        await c.get(f"/v1/admin/reports/drops/{d}", headers=rig.admin_headers("SUPPORT")),
        seen,
    )
    _json(
        contract, "GET", REPORT, await c.get(f"/v1/admin/reports/drops/{uuid.uuid4()}", headers=finance), seen
    )
    _json(contract, "GET", REPORT, await c.get("/v1/admin/reports/drops/nope", headers=finance), seen)
    month = today.strftime("%Y-%m")
    assert _csv_header(
        await c.get("/v1/admin/reports/drops", params={"month": month}, headers=finance)
    ) == list(REPORT_COLUMNS)
    report_schema = contract["components"]["schemas"]["AdminDropReport"]
    assert list(REPORT_COLUMNS) == report_schema["required"] == list(report_schema["properties"])
    pack = await c.get("/v1/admin/reports/compliance", params={"month": month}, headers=finance)
    assert _csv_header(pack) == ["section", "metric", "value"]
    for path in (ROWS, PACK):
        url = "/v1" + path
        _json(contract, "GET", path, await c.get(url, params={"month": month}), seen)  # 401
        _json(
            contract,
            "GET",
            path,
            await c.get(url, params={"month": month}, headers=rig.admin_headers("SUPPORT")),
            seen,
        )
        _json(contract, "GET", path, await c.get(url, params={"month": "2026-13"}, headers=finance), seen)

    expected = {
        f"GET {BIDS} 200", f"GET {BIDS} 404", f"GET {BIDS} 422", f"GET {LOG} 404", f"GET {LOG} 422",
        f"GET {BIDS} 401 UNAUTHENTICATED", f"GET {BIDS} 403 NOT_REGISTERED", f"GET {BIDS} 403 FORBIDDEN",
        f"GET {LOG} 409 INVALID_STATE",
        f"GET {RESULT} 200", f"GET {RESULT} 401", f"GET {RESULT} 404", f"GET {RESULT} 409",
        f"GET {RESULT} 422",
        f"GET {DAILY} 200", f"GET {DAILY} 404", f"GET {DAILY} 422", f"POST {CASES} 201", f"POST {CASES} 401",
        f"POST {CASES} 422", f"POST {CASES} 429", f"GET {DESK} 200", f"GET {DESK} 401", f"GET {DESK} 403",
        f"GET {DESK} 422", f"GET {REPORT} 200", f"GET {REPORT} 401", f"GET {REPORT} 403", f"GET {REPORT} 404",
        f"GET {REPORT} 422", f"GET {ROWS} 401", f"GET {ROWS} 403", f"GET {ROWS} 422", f"GET {PACK} 401",
        f"GET {PACK} 403", f"GET {PACK} 422",
    }  # fmt: skip
    assert expected <= seen, sorted(expected - seen)


async def test_support_request_schema_matches_the_code(rig: ApiRig, contract: dict[str, Any]) -> None:
    validator = Draft202012Validator(
        _request_schema(contract, "POST", CASES), format_checker=Draft202012Validator.FORMAT_CHECKER
    )
    ran = await ran_drop(rig, bidders=2, bids=2, finish=False)
    me = ran.bidders[0]
    async with rig.engine.connect() as conn:
        from sqlalchemy import text

        mine = [
            str(r.id)
            for r in await conn.execute(text("SELECT id FROM bids WHERE user_id = :u"), {"u": me.user_id})
        ]
    bodies: list[Any] = [
        {"category": "BID", "message": "help"},
        {"category": "BID", "dropId": str(ran.drop_id), "bidIds": mine, "message": "help"},
        {"category": "PRIZE", "bidIds": [], "message": "m" * 2000},
        {"category": "BID", "message": "m" * 2001},
        {"category": "BID", "message": ""},
        {"category": "SPAM", "message": "x"},
        {"category": "BID"},
        {"message": "x"},
        {"category": "BID", "message": "x", "x": 1},
        {"category": "BID", "message": "x", "bidIds": [mine[0], mine[0]]},
        {"category": "BID", "message": "x", "bidIds": "nope"},
        {"category": "BID", "message": "x", "dropId": "nope"},
        {"category": "BID", "message": 7},
        [],
    ]
    for body in bodies:
        resp = await rig.client.post("/v1/support/cases", json=body, headers=me.headers())
        valid = validator.is_valid(body)
        assert (resp.status_code == 201) == valid, (body, resp.status_code, resp.text)
        if not valid:
            assert resp.status_code == 422
        await rig.redis.flushdb() if rig.redis is not None else None  # the support rate limit
