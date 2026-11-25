"""B12 load scenarios (plan §4.1): `make load [SCENARIO=s1|s2|s3|s4|k]`, never `make verify` (D3).

A run passes when it is correct (plan §4.4: invariants, every acknowledged bid once, no 5xx but 503 with
`Retry-After`, a clean PII scan, every viewer saw every bid and the end). The TDD §10.1 targets are compared
and printed as met or missed: a missed one goes to the gap plan, not to a red test (criterion 1).
Numbers go to `build/load_<scenario>.json`.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.shared.config import Settings
from app.shared.db import db_now_ms, snapshot, tx
from tests._api import CONSENT_VERSION
from tests._bidders import make_bidders, register
from tests._db import ADMIN_A, ADMIN_B, set_test_flags
from tests._drops import insert_drop, insert_product
from tests._perf import report
from tests._stack import Stack
from tests.load._measure import knee, per_second, percentiles, table
from tests.load._scenario import BALANCE_SANTIM, Rig, Run, Scenario, _jwt_keys, run_scenario
from tools.admin_token import load_signing_key, mint_admin_token

pytestmark = [pytest.mark.slow, pytest.mark.load]
P95_LIMIT_MS = 150.0  # TDD §10.1: bid API p95 (server)


async def _finish(run: Run, name: str) -> dict[str, Any]:
    problems = await run.check()  # first: what it counts goes into the report too
    report(name, run.figures)
    print(f"\n{name}: {run.figures['bids']}\n{table(run.figures['verdicts'])}")  # noqa: T201 - `make load` shows it
    assert not problems, problems
    return run.figures


async def test_s1_one_drop_at_target(rig: Rig) -> None:
    """20,000 viewers and 200 bids/s on one drop for 10 minutes (TDD §10.1)."""
    run = await run_scenario(rig, Scenario.from_env("s1", sockets=20_000, rate=200, seconds=600))
    await _finish(run, "load_s1")


async def test_s2_twenty_drops(rig: Rig) -> None:
    """D7 = A: 20 LIVE drops sharing the targets (10 bids/s and 1,000 viewers each)."""
    run = await run_scenario(rig, Scenario.from_env("s2", sockets=20_000, rate=200, seconds=600, drops=20))
    await _finish(run, "load_s2")


def _window(bids: list[dict[str, Any]], start: float, end: float) -> dict[str, Any]:
    inside = [b for b in bids if start <= b["t"] < end and b["status"]]
    return {
        "http_ms": percentiles([b["ms"] for b in inside]),
        "503": sum(1 for b in inside if b["status"] == 503),
        "accepted_per_s": per_second([b["t"] for b in inside if b["status"] == 201]),
    }


async def test_s3_signup_burst_during_a_drop(rig: Rig) -> None:
    """B04 decision 3, criterion 4: 50 new users/s (login + consent) for 5 minutes during a live drop. No 5xx
    but 503 + `Retry-After`, and the drop's bid p95 stays within 150 ms. D9 decides if the audit lock is the
    bottleneck."""
    bid_rate = float(os.environ.get("DROP_BURST_BID_RATE", "100"))
    sc = Scenario.from_env(
        "s3", sockets=5_000, rate=bid_rate, seconds=420, signup_rate=50, signup_seconds=300, signup_after_s=60
    )
    run = await run_scenario(rig, sc)
    after = sc.signup_after_s + sc.signup_seconds
    windows = {
        "before": _window(run.bids, 0, sc.signup_after_s),
        "during": _window(run.bids, sc.signup_after_s, after),
        "after": _window(run.bids, after, sc.seconds),
    }
    signups = run.figures["signups"]
    consents = signups["consented"]
    waits = sorted(run.audit_waits_ms)
    # D9: consents whose audit-lock wait the sampler didn't see (< 10 ms) count as 0
    audit_p95 = percentiles(waits + [0.0] * max(0, consents - len(waits))).get("p95", 0.0)
    consent_p95 = signups["consent_ms"].get("p95", 0.0)
    consent_503 = int(signups["consent_statuses"].get("503", 0))
    bottleneck = (consent_p95 > P95_LIMIT_MS and audit_p95 > consent_p95 / 2) or (
        consent_503 > 0 and signups["audit_lock"]["longest_ms"] >= 1900
    )
    run.figures["s3"] = {
        "bid_windows": windows,
        "audit_wait_p95_ms": audit_p95,
        "audit_lock_is_the_bottleneck": bottleneck,  # D9 = A
    }
    await _finish(run, "load_s3")
    assert signups["server_errors_without_retry_after"] == 0, signups
    during = windows["during"]["http_ms"]
    assert during.get("p95", 0) <= P95_LIMIT_MS, (
        f"bid p95 {during.get('p95')} ms during the burst (limit {P95_LIMIT_MS} ms): {windows}"
    )


@pytest.mark.parametrize("apis", [1, 2, 4])
async def test_k_capacity_knee(rig: Rig, apis: int) -> None:
    """D8 = A: the highest rate one drop holds with bid p95 ≤ 150 ms, with 1, 2 and 4 API processes. At
    saturation the drop row is the queue, so the hold is about 1 / the highest accepted rate."""
    rates = tuple(float(r) for r in os.environ.get("DROP_KNEE_RATES", "100,150,200,250,300").split(","))
    seconds = float(os.environ.get("DROP_KNEE_S", "60"))
    sc = Scenario(
        f"k{apis}",
        sockets=int(os.environ.get("DROP_KNEE_SOCKETS", "2000")),
        rate=rates[0],
        seconds=seconds,
        apis=apis,
        steps=tuple((r, seconds) for r in rates),
        reset_s=10,
        settle_s=5,
        socket_clients=4,
        bid_clients=4,
    )
    run = await run_scenario(rig, sc)
    rows: list[dict[str, Any]] = []
    for step, (rate, _) in enumerate(sc.steps):
        inside = [b for b in run.bids if b["step"] == step and b["status"]]
        accepted = [b["at"] for b in inside if b["status"] == 201]
        stats = percentiles([b["ms"] for b in inside])
        rows.append(
            {
                "offered": rate,
                "achieved": per_second(accepted),
                "p50_ms": stats.get("p50"),
                "p95_ms": stats.get("p95"),
                "p99_ms": stats.get("p99"),
                "503": sum(1 for b in inside if b["status"] == 503),
            }
        )
    best = max((r["achieved"] for r in rows), default=0.0)
    top = rows[-1] if rows else None
    saturated = top is not None and top["achieved"] < 0.95 * top["offered"]
    run.figures["knee"] = {
        "api_processes": apis,
        "rows": rows,
        "knee_bids_per_s": knee(rows, p95_limit_ms=P95_LIMIT_MS),
        "saturated": saturated,
        # the drop row is the queue at saturation: one bid holds it about 1 / the rate it tops out at
        "hold_ms_at_saturation": round(1000 / best, 2) if saturated and best else None,
    }
    print(f"\nk{apis}: {run.figures['knee']}")  # noqa: T201 - `make load` shows it
    await _finish(run, f"load_k{apis}")


# ------------------------------------------------------------------ S4: a cancel at launch size
async def _admin(
    client: httpx.AsyncClient, api: str, drop: uuid.UUID, sub: uuid.UUID, signer: Any, body: dict[str, Any]
) -> httpx.Response:
    token = mint_admin_token(signer, role="OPS", sub=sub)
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())}
    return await client.post(f"{api}/v1/admin/drops/{drop}/cancel", json=body, headers=headers, timeout=120)


# B12 money review F6: each user's spend counters hold exactly the spends that weren't refunded, on the Addis
# day and month they were charged to (a bid's accepted_at, a registration's registered_at)
SPEND_COUNTER_MISMATCHES = """
WITH charges AS (
  SELECT e.user_id, b.accepted_at AS charged_at, -e.amount_santim AS santim
  FROM ledger_entries e JOIN bids b ON b.id = e.ref_id
  WHERE e.type = 'BID_DEBIT'
    AND NOT EXISTS (SELECT 1 FROM ledger_entries r WHERE r.reverses_entry_id = e.id)
  UNION ALL
  SELECT e.user_id, g.registered_at, -e.amount_santim
  FROM ledger_entries e JOIN registrations g ON g.drop_id = e.ref_id AND g.user_id = e.user_id
  WHERE e.type = 'ENTRY_FEE_DEBIT'
    AND NOT EXISTS (SELECT 1 FROM ledger_entries r WHERE r.reverses_entry_id = e.id)
), expected AS (
  SELECT user_id, 'D:' || to_char(charged_at AT TIME ZONE 'Africa/Addis_Ababa', 'YYYY-MM-DD') AS period,
         sum(santim) AS santim
  FROM charges GROUP BY 1, 2
  UNION ALL
  SELECT user_id, 'M:' || to_char(charged_at AT TIME ZONE 'Africa/Addis_Ababa', 'YYYY-MM'), sum(santim)
  FROM charges GROUP BY 1, 2
)
SELECT count(*) FROM spend_counters c FULL JOIN expected x ON x.user_id = c.user_id AND x.period = c.period
WHERE coalesce(c.spent_santim, 0) <> coalesce(x.santim, 0)
"""


async def test_s4_cancel_at_launch_size(rig: Rig) -> None:
    """B07 plan D14: a cancel runs in one transaction, holding the drop and every refunded wallet. How long,
    at 5,000 registrations (ETB 10 each) and 2,000 bidders × 5 bids, and what a second drop's bids see while
    it runs (1,000 of its bidders are also in the cancelled drop). A batched cancel, if needed, is B12c.

    The cancel must happen (B12 money review F1): `DROP_CANCEL_MAY_FAIL=1` accepts a refused one as the
    measured result (the trigger for B12c), and then nothing of the drop may be refunded."""
    may_fail = os.environ.get("DROP_CANCEL_MAY_FAIL") == "1"
    registrations = int(os.environ.get("DROP_CANCEL_REGISTRATIONS", "5000"))
    bidders = int(os.environ.get("DROP_CANCEL_BIDDERS", "2000"))
    shared = min(1000, bidders)
    sc = Scenario("s4", sockets=0, rate=150, seconds=bidders * 5 / 150, apis=2, entry_fee_santim=1000)
    stack = Stack(rig.urls, rig.keys, rig.redis_url, rig.work / "logs")
    run = Run(sc, rig, stack)
    settings = Settings(_env_file=None, access_token_ttl_s=3600, consent_version=CONSENT_VERSION)
    await set_test_flags(rig.urls, PAID_BIDDING_ENABLED=True)  # entry fees and bids are paid
    async with tx(rig.app) as conn:
        product = await insert_product(conn)
        now = await db_now_ms(conn)
        cancelled, _ = await insert_drop(
            conn, product, status="SCHEDULED", start_at=now + timedelta(hours=1), entry_fee_santim=1000,
            ladder=DEFAULT_LADDER_SANTIM, phases=((0, 60),), min_registrations=1,
        )  # fmt: skip
        other, _ = await insert_drop(
            conn, product, status="SCHEDULED", start_at=now + timedelta(hours=1), entry_fee_santim=0,
            ladder=DEFAULT_LADDER_SANTIM, phases=((0, 60),), min_registrations=1,
        )  # fmt: skip
    users = await make_bidders(
        rig.app, _jwt_keys(rig.keys), settings, cancelled, registrations,
        balance_santim=BALANCE_SANTIM + 1000, entry_fee_santim=1000, prefix="S4",
    )  # fmt: skip
    async with tx(rig.app) as conn:
        now = await db_now_ms(conn)
        for user in users[:shared]:
            await register(conn, other, user.user_id, 0, now)
    run.drops = [cancelled, other]
    signer = load_signing_key(rig.keys.admin_private)
    try:
        await run.start()
        await run.start_drops()
        # phase 1: the bids the cancel will refund, on the cancelled drop only
        run.tokens = {str(cancelled): [u.token for u in users[:bidders]]}
        run.next_bid = {str(cancelled): [1] * bidders}
        await run.bid()
        phase1_bids = list(run.bids)
        phase1 = len([b for b in phase1_bids if b["status"] == 201])
        # phase 2: bids on the other drop by the shared users, and the cancel in the middle of them
        run.tokens = {str(other): [u.token for u in users[:shared]]}
        run.next_bid = {str(other): [1] * shared}
        run.bids, run.steps = [], []
        timing: dict[str, Any] = {}

        async def cancel(_: Run) -> None:
            await asyncio.sleep(10)
            api = run.apis[0].url
            async with httpx.AsyncClient() as client:
                asked = await _admin(
                    client, api, cancelled, ADMIN_A, signer, {"reason": "load test: the supplier failed"}
                )
                assert asked.status_code == 202, asked.text
                started = time.monotonic()
                timing["t_start"] = time.time() - run.started_at
                done = await _admin(
                    client, api, cancelled, ADMIN_B, signer,
                    {"reason": "load test: confirmed", "approvalId": asked.json()["approvalId"]},
                )  # fmt: skip
                timing.update(
                    {
                        "approve_ms": round((time.monotonic() - started) * 1000, 1),
                        "status": done.status_code,
                        "code": done.json().get("code") if done.status_code != 200 else None,
                        "t_end": time.time() - run.started_at,
                    }
                )

        run.scenario = Scenario("s4b", sockets=0, rate=50, seconds=60, apis=2)
        await run.bid(cancel)
    finally:
        run.scrub()
        run.close_stack()
    phase2_bids = list(run.bids)
    run.bids = phase1_bids + phase2_bids  # B12 money review F4: both phases are checked from here on
    async with snapshot(rig.readonly) as conn:
        status = (
            await conn.execute(text("SELECT status FROM drops WHERE id = :d"), {"d": cancelled})
        ).scalar_one()
        counted = (
            await conn.execute(
                text(
                    "SELECT (SELECT count(*) FROM ledger_entries "
                    "        WHERE type = 'ENTRY_FEE_REFUND' AND ref_id = :d), "
                    "       (SELECT count(*) FROM ledger_entries e JOIN bids b ON b.id = e.ref_id "
                    "        WHERE e.type = 'DROP_CANCEL_REFUND' AND b.drop_id = :d), "
                    "       (SELECT count(*) FROM registrations WHERE drop_id = :d), "
                    "       (SELECT count(*) FROM bids WHERE drop_id = :d AND paid_with = 'BALANCE')"
                ),
                {"d": cancelled},
            )
        ).one()
        spend_mismatches = int((await conn.execute(text(SPEND_COUNTER_MISMATCHES))).scalar_one())
    # B12 money review F5: per drop, and against the DB's own bids (a lost answer can still have committed)
    refunds = {
        "ENTRY_FEE_REFUND": int(counted[0]),
        "DROP_CANCEL_REFUND": int(counted[1]),
        "registrations": int(counted[2]),
        "paid_bids": int(counted[3]),
    }
    during = [
        b for b in phase2_bids if timing and timing["t_start"] <= b["t"] <= timing["t_end"] and b["status"]
    ]
    run.figures = {
        "registrations": registrations,
        "bids_refunded_expected": phase1,
        "cancel": timing,
        "status": status,
        "refunds": refunds,
        "other_drop_during_the_cancel": {
            "http_ms": percentiles([b["ms"] for b in during]),
            "outcomes": {s: sum(1 for b in during if f"{b['status']} {b.get('code') or ''}".strip() == s)
                         for s in {f"{b['status']} {b.get('code') or ''}".strip() for b in during}},
        },
        "bids": run.server_errors(),
        "spend_counter_mismatches": spend_mismatches,
    }  # fmt: skip
    problems = await run.check()  # both phases: every answer, every acknowledged bid, every log
    report("load_s4", run.figures)
    print(f"\ns4: {run.figures}")  # noqa: T201 - `make load` shows it
    assert not problems, problems
    assert spend_mismatches == 0, f"{spend_mismatches} spend counters disagree with the ledger"
    if may_fail and status != "CANCELLED":
        assert refunds["ENTRY_FEE_REFUND"] == refunds["DROP_CANCEL_REFUND"] == 0, refunds
        return
    assert (timing.get("status"), status) == (200, "CANCELLED"), (timing, status)
    assert refunds["ENTRY_FEE_REFUND"] == refunds["registrations"] == registrations, refunds
    assert refunds["DROP_CANCEL_REFUND"] == refunds["paid_bids"], refunds
    assert phase1 <= refunds["paid_bids"], (phase1, refunds)  # every acknowledged bid was refunded
