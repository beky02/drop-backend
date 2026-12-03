"""B05 join and leave (TDD §5.5) through the real API: criteria 2–6, the flag, the play gate, the outbox.

"Nothing written" = no new rows in registrations, ledger_entries, spend_counters, outbox (registered events)
or idempotency_keys, and the wallet's balance and version are unchanged.
"""

from __future__ import annotations

import csv
import json
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.limits import addis_day_key, addis_month_key
from app.modules.invariants.interface import check_all
from app.shared.db import snapshot, tx
from tests._api import ApiRig
from tests._db import DbUrls
from tests._drops import legacy_gate_postpone, move_status

pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parents[2]
FEE = 1000  # ETB 10, the design's default entry fee


def _limits_row(case: str) -> dict[str, str]:
    path = ROOT / "contracts" / "golden" / "limits_cases.csv"
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.startswith("#")]
    rows = {r["case"]: r for r in csv.DictReader(lines)}
    return rows[case]


async def _join(
    api: ApiRig, session: dict[str, Any], drop_id: uuid.UUID, key: uuid.UUID | None = None
) -> Any:
    return await api.client.post(
        f"/v1/drops/{drop_id}/registrations", headers=api.write_headers(session, key)
    )


async def _leave(
    api: ApiRig, session: dict[str, Any], drop_id: uuid.UUID, key: uuid.UUID | None = None
) -> Any:
    return await api.client.delete(
        f"/v1/drops/{drop_id}/registrations", headers=api.write_headers(session, key)
    )


async def _footprint(engine: AsyncEngine, user_id: uuid.UUID) -> dict[str, Any]:
    async with snapshot(engine) as conn:

        async def n(sql: str) -> int:
            return int((await conn.execute(text(sql), {"u": user_id})).scalar_one())

        wallet = (
            await conn.execute(
                text("SELECT balance_santim, version FROM wallets WHERE user_id = :u"), {"u": user_id}
            )
        ).first()
        return {
            "registrations": await n("SELECT count(*) FROM registrations WHERE user_id = :u"),
            "ledger": await n("SELECT count(*) FROM ledger_entries WHERE user_id = :u"),
            "counters": await n(
                "SELECT coalesce(sum(spent_santim), 0) FROM spend_counters WHERE user_id = :u"
            ),
            "idempotency": await n("SELECT count(*) FROM idempotency_keys WHERE user_id = :u"),
            "registered_events": await n("SELECT count(*) FROM outbox WHERE payload->>'type' = 'registered'"),
            "wallet": None if wallet is None else tuple(wallet),
        }


async def _set_drop_times(engine: AsyncEngine, drop_id: uuid.UUID, *, start_in: timedelta) -> None:
    """Move a SCHEDULED drop's start (the engine hasn't run: status stays SCHEDULED)."""
    async with tx(engine) as conn:
        await conn.execute(
            text(
                "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) + :d, "
                "registration_opens_at = date_trunc('milliseconds', clock_timestamp()) + :d "
                "- interval '1 day' WHERE id = :id"
            ),
            {"d": start_in, "id": drop_id},
        )


async def _registered_events(engine: AsyncEngine, drop_id: uuid.UUID) -> list[dict[str, Any]]:
    async with snapshot(engine) as conn:
        rows = await conn.execute(
            text("SELECT payload FROM outbox WHERE topic = :t ORDER BY id"), {"t": f"drop.{drop_id}"}
        )
        return [json.loads(p) if isinstance(p, str) else p for (p,) in rows]


# ------------------------------------------------------------------ criterion 2
@pytest.mark.usefixtures("paid_flags_on")
async def test_join_insufficient_funds_shortfall_nothing_written(api: ApiRig) -> None:
    session = await api.consented_session()
    user = await api.fund(session, 600)  # ETB 6
    drop = await api.scheduled_drop(entry_fee_santim=FEE)  # ETB 10
    before = await _footprint(api.engine, user)
    resp = await _join(api, session, drop)
    assert resp.status_code == 409, resp.text
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert resp.json()["code"] == "INSUFFICIENT_FUNDS"
    assert resp.json()["shortfallSantim"] == 400
    assert await _footprint(api.engine, user) == before
    assert before["wallet"] == (600, 1)


@pytest.mark.usefixtures("paid_flags_on")
async def test_join_with_no_wallet_shortfall_is_the_fee(api: ApiRig) -> None:
    session = await api.consented_session()
    drop = await api.scheduled_drop(entry_fee_santim=FEE)
    resp = await _join(api, session, drop)
    assert (resp.status_code, resp.json()["shortfallSantim"]) == (409, FEE)


# ------------------------------------------------------------------ criterion 3
@pytest.mark.usefixtures("paid_flags_on")
async def test_join_same_key_twice_one_entry_same_body(api: ApiRig) -> None:
    session = await api.consented_session()
    user = await api.fund(session, 5000)
    drop = await api.scheduled_drop(entry_fee_santim=FEE)
    key = uuid.uuid4()
    first, second = await _join(api, session, drop, key), await _join(api, session, drop, key)
    assert first.status_code == second.status_code == 201, (first.text, second.text)
    assert first.json() == second.json()
    assert first.json()["entryFeeSantim"] == FEE and first.json()["balanceAfterSantim"] == 4000
    async with snapshot(api.engine) as conn:
        debits = (
            await conn.execute(
                text("SELECT count(*) FROM ledger_entries WHERE user_id = :u AND type = 'ENTRY_FEE_DEBIT'"),
                {"u": user},
            )
        ).scalar_one()
    assert debits == 1
    fp = await _footprint(api.engine, user)
    assert fp["wallet"] == (4000, 2) and fp["registrations"] == 1 and fp["counters"] == 2 * FEE  # day + month
    assert len(await _registered_events(api.engine, drop)) == 1


@pytest.mark.usefixtures("paid_flags_on")
async def test_low_balance_topup_then_same_key_charges_once(api: ApiRig) -> None:
    """TDD §5.5 A4b: 409 with the shortfall → top up → the same key again → joined, charged once."""
    session = await api.consented_session()
    user = await api.fund(session, 600)
    drop = await api.scheduled_drop(entry_fee_santim=FEE)
    key = uuid.uuid4()
    short = await _join(api, session, drop, key)
    assert (short.status_code, short.json()["shortfallSantim"]) == (409, 400)
    await api.fund(session, 400)
    joined = await _join(api, session, drop, key)
    again = await _join(api, session, drop, key)
    assert joined.status_code == again.status_code == 201
    assert joined.json() == again.json() and joined.json()["balanceAfterSantim"] == 0
    fp = await _footprint(api.engine, user)
    assert fp["ledger"] == 3  # two credits, one entry debit


@pytest.mark.usefixtures("paid_flags_on")
async def test_join_again_new_key_200_existing(api: ApiRig) -> None:
    session = await api.consented_session()
    await api.fund(session, 5000)
    drop = await api.scheduled_drop(entry_fee_santim=FEE)
    first = await _join(api, session, drop)
    await api.fund(session, 100)
    again = await _join(api, session, drop)  # a new key: ALREADY_JOINED
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["registeredAt"] == first.json()["registeredAt"]
    assert again.json()["entryFeeSantim"] == FEE
    assert again.json()["balanceAfterSantim"] == 4100  # the current balance, nothing charged
    assert len(await _registered_events(api.engine, drop)) == 1


async def test_one_key_on_two_drops_is_a_different_request(api: ApiRig) -> None:
    session = await api.consented_session()
    a, b = await api.scheduled_drop(entry_fee_santim=0), await api.scheduled_drop(entry_fee_santim=0)
    key = uuid.uuid4()
    assert (await _join(api, session, a, key)).status_code == 201
    reused = await _join(api, session, b, key)
    assert (reused.status_code, reused.json()["code"]) == (422, "VALIDATION")


# ------------------------------------------------------------------ criterion 4
@pytest.mark.usefixtures("paid_flags_on")
async def test_join_after_start_at_before_the_engine_starts_it_joins(api: ApiRig) -> None:
    """B20a (ADR-019 §1): joining no longer closes at `start_at`; a SCHEDULED drop the engine hasn't started
    yet still takes joins (from the start time on, under the drop's `FOR UPDATE`)."""
    session = await api.consented_session()
    user = await api.fund(session, 5000)
    drop = await api.scheduled_drop(entry_fee_santim=FEE)
    await _set_drop_times(api.engine, drop, start_in=-timedelta(seconds=1))  # engine hasn't started it
    resp = await _join(api, session, drop)
    assert resp.status_code == 201, resp.text
    assert (resp.json()["entryFeeSantim"], resp.json()["balanceAfterSantim"]) == (FEE, 5000 - FEE)
    async with snapshot(api.engine) as conn:
        registered_at, start_at = (
            await conn.execute(
                text(
                    "SELECT r.registered_at, d.start_at FROM registrations r "
                    "JOIN drops d ON d.id = r.drop_id WHERE r.drop_id = :d AND r.user_id = :u"
                ),
                {"d": drop, "u": user},
            )
        ).one()
    assert registered_at >= start_at  # a registration after the start time, before the drop went LIVE


@pytest.mark.parametrize("status", ["PAUSED", "POSTPONED", "CANCELLED", "AWARDED"])  # LIVE: test_join_live.py
async def test_join_drop_not_scheduled_join_closed(api: ApiRig, status: str) -> None:
    session = await api.consented_session()
    drop = await api.scheduled_drop(entry_fee_santim=0)
    if status == "POSTPONED":  # an old gate postpone (B25d: no transition makes one since 0024)
        await legacy_gate_postpone(api.engine, drop, events=False)
    else:
        async with tx(api.engine) as conn:
            await move_status(conn, drop, status)  # through real transitions (B07 status guard)
    resp = await _join(api, session, drop)
    assert (resp.status_code, resp.json()["code"]) == (409, "JOIN_CLOSED")


async def test_join_before_registration_opens_join_closed(api: ApiRig) -> None:
    """Plan D4: the drop is listed before `registrationOpensAt`, but join waits for it."""
    session = await api.consented_session()
    drop = await api.scheduled_drop(
        entry_fee_santim=0, start_in=timedelta(days=2), opens_before_start=timedelta(days=1)
    )
    resp = await _join(api, session, drop)
    assert (resp.status_code, resp.json()["code"]) == (409, "JOIN_CLOSED")
    assert "registration opens at" in resp.json()["detail"]


async def test_join_unknown_or_draft_drop_404(api: ApiRig) -> None:
    session = await api.consented_session()
    draft = await api.create_drop(await api.drop_body(entry_fee_santim=0))
    for drop_id in (draft["id"], str(uuid.uuid4())):
        resp = await api.client.post(f"/v1/drops/{drop_id}/registrations", headers=api.write_headers(session))
        assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND")
    bad = await api.client.post("/v1/drops/not-a-uuid/registrations", headers=api.write_headers(session))
    assert bad.status_code == 422


# ------------------------------------------------------------------ criterion 5
@pytest.mark.usefixtures("paid_flags_on")
async def test_leave_paid_cannot_leave_paid(api: ApiRig) -> None:
    session = await api.consented_session()
    user = await api.fund(session, 5000)
    drop = await api.scheduled_drop(entry_fee_santim=FEE)
    assert (await _join(api, session, drop)).status_code == 201
    before = await _footprint(api.engine, user)
    resp = await _leave(api, session, drop)
    assert (resp.status_code, resp.json()["code"]) == (409, "CANNOT_LEAVE_PAID")
    assert await _footprint(api.engine, user) == before


async def test_leave_free_204(api: ApiRig) -> None:
    session = await api.consented_session()
    other = await api.consented_session("251911000001")
    drop = await api.scheduled_drop(entry_fee_santim=0)
    assert (await _join(api, session, drop)).status_code == 201
    assert (await _join(api, other, drop)).status_code == 201
    resp = await _leave(api, session, drop)
    assert (resp.status_code, resp.content) == (204, b"")
    user = await api.user_id(session)
    assert (await _footprint(api.engine, user))["registrations"] == 0
    counts = [e["registeredCount"] for e in await _registered_events(api.engine, drop)]
    assert counts == [1, 2, 1]
    assert (await _join(api, session, drop)).status_code == 201  # joining again works


async def test_leave_same_key_replays_204(api: ApiRig) -> None:
    session = await api.consented_session()
    drop = await api.scheduled_drop(entry_fee_santim=0)
    await _join(api, session, drop)
    key = uuid.uuid4()
    assert (await _leave(api, session, drop, key)).status_code == 204
    assert (await _leave(api, session, drop, key)).status_code == 204
    assert len(await _registered_events(api.engine, drop)) == 2  # join + one leave


async def test_leave_not_registered_204(api: ApiRig) -> None:
    session = await api.consented_session()
    drop = await api.scheduled_drop(entry_fee_santim=0)
    assert (await _leave(api, session, drop)).status_code == 204
    assert await _registered_events(api.engine, drop) == []


async def test_leave_after_start_join_closed(api: ApiRig) -> None:
    session = await api.consented_session()
    drop = await api.scheduled_drop(entry_fee_santim=0)
    await _join(api, session, drop)
    await _set_drop_times(api.engine, drop, start_in=-timedelta(seconds=1))
    resp = await _leave(api, session, drop)
    assert (resp.status_code, resp.json()["code"]) == (409, "JOIN_CLOSED")


# ------------------------------------------------------------------ criterion 6
@pytest.mark.usefixtures("paid_flags_on")
async def test_entry_counts_row_via_join(api: ApiRig) -> None:
    """`limits_cases.csv: entry_counts` through the join: the entry fee is checked against the daily limit."""
    row = _limits_row("entry_counts")
    assert row["expected"] == "LIMIT_REACHED_DAILY"
    session = await api.consented_session()
    user = await api.fund(session, 50_000)
    drop = await api.scheduled_drop(entry_fee_santim=int(row["charge_santim"]))
    now = await api.db_now()
    async with tx(api.engine) as conn:
        await conn.execute(
            text(
                "INSERT INTO user_limits (user_id, daily_limit_santim, monthly_limit_santim) "
                "VALUES (:u, :d, :m)"
            ),
            {"u": user, "d": int(row["daily_limit_santim"]), "m": int(row["monthly_limit_santim"])},
        )
        for period, spent in (
            (addis_day_key(now), row["today_spent_santim"]),
            (addis_month_key(now), row["month_spent_santim"]),
        ):
            await conn.execute(
                text("INSERT INTO spend_counters (user_id, period, spent_santim) VALUES (:u, :p, :s)"),
                {"u": user, "p": period, "s": int(spent)},
            )
    before = await _footprint(api.engine, user)
    resp = await _join(api, session, drop)
    assert (resp.status_code, resp.json()["code"]) == (409, "LIMIT_REACHED_DAILY")
    assert await _footprint(api.engine, user) == before


@pytest.mark.usefixtures("paid_flags_on")
async def test_join_charges_day_and_month_counters(api: ApiRig) -> None:
    session = await api.consented_session()
    user = await api.fund(session, 5000)
    drop = await api.scheduled_drop(entry_fee_santim=FEE)
    assert (await _join(api, session, drop)).status_code == 201
    now = await api.db_now()
    async with snapshot(api.engine) as conn:
        result = await conn.execute(
            text("SELECT period, spent_santim FROM spend_counters WHERE user_id = :u"), {"u": user}
        )
        rows: dict[str, int] = {str(p): int(v) for p, v in result.all()}
    assert rows == {addis_day_key(now): FEE, addis_month_key(now): FEE}
    assert (await api.me(session))["limits"]["todaySpentSantim"] == FEE


@pytest.mark.usefixtures("paid_flags_on")
async def test_join_monthly_limit_reached(api: ApiRig) -> None:
    session = await api.consented_session()
    user = await api.fund(session, 5000)
    drop = await api.scheduled_drop(entry_fee_santim=FEE)
    now = await api.db_now()
    async with tx(api.engine) as conn:
        await conn.execute(
            text("INSERT INTO spend_counters (user_id, period, spent_santim) VALUES (:u, :p, 199500)"),
            {"u": user, "p": addis_month_key(now)},
        )
    resp = await _join(api, session, drop)
    assert (resp.status_code, resp.json()["code"]) == (409, "LIMIT_REACHED_MONTHLY")


# ------------------------------------------------------------------ flag
async def test_paid_join_flag_off_nothing_written(api: ApiRig, clean_db: DbUrls) -> None:
    from tests._db import set_test_flags

    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    session = await api.consented_session()
    user = await api.fund(session, 5000)
    drop = await api.scheduled_drop(entry_fee_santim=FEE)
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=False)
    before = await _footprint(api.engine, user)
    resp = await _join(api, session, drop)
    assert (resp.status_code, resp.json()["code"]) == (409, "FLAG_OFF")
    assert await _footprint(api.engine, user) == before


async def test_free_join_with_all_flags_off_ok(api: ApiRig) -> None:
    session = await api.consented_session()
    drop = await api.scheduled_drop(entry_fee_santim=0)
    resp = await _join(api, session, drop)
    assert resp.status_code == 201
    assert resp.json()["entryFeeSantim"] == 0 and resp.json()["balanceAfterSantim"] == 0


async def test_flag_off_between_check_and_debit_db_refuses(
    api: ApiRig, clean_db: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The app check says ON (a stale read), the flag is OFF in the DB: the ADR-009 trigger refuses."""
    from app.modules.registrations import service
    from tests._db import set_test_flags

    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=True)
    session = await api.consented_session()
    user = await api.fund(session, 5000)
    drop = await api.scheduled_drop(entry_fee_santim=FEE)
    await set_test_flags(clean_db, PAID_BIDDING_ENABLED=False)

    async def stale(*_: object) -> bool:
        return True

    monkeypatch.setattr(service, "is_enabled", stale)
    before = await _footprint(api.engine, user)
    resp = await _join(api, session, drop)
    assert (resp.status_code, resp.json()["code"]) == (409, "FLAG_OFF")
    assert await _footprint(api.engine, user) == before


# ------------------------------------------------------------------ play gate
async def _set_restrictions(engine: AsyncEngine, user: uuid.UUID, *, excluded: bool, on_break: bool) -> None:
    async with tx(engine) as conn:
        await conn.execute(
            text(
                "INSERT INTO user_limits (user_id, excluded_until, break_until) VALUES (:u, "
                "CASE WHEN :ex THEN clock_timestamp() + interval '30 days' END, "
                "CASE WHEN :br THEN date_trunc('milliseconds', clock_timestamp()) + interval '1 day' END) "
                "ON CONFLICT (user_id) DO UPDATE SET excluded_until = EXCLUDED.excluded_until, "
                "break_until = EXCLUDED.break_until"
            ),
            {"u": user, "ex": excluded, "br": on_break},
        )


async def test_join_excluded_checked_before_break(api: ApiRig) -> None:
    session = await api.consented_session()
    user = await api.user_id(session)
    drop = await api.scheduled_drop(entry_fee_santim=0)
    await _set_restrictions(api.engine, user, excluded=True, on_break=True)
    resp = await _join(api, session, drop)
    assert (resp.status_code, resp.json()["code"]) == (409, "EXCLUDED")
    assert "breakUntil" not in resp.json()


async def test_join_on_break_has_break_until(api: ApiRig) -> None:
    """Closes B04 criterion 4 for join: a 24h break → 409 ON_BREAK with the same breakUntil as /me."""
    session = await api.consented_session()
    drop = await api.scheduled_drop(entry_fee_santim=0)
    took = await api.client.post("/v1/me/break", json={"duration": "24h"}, headers=api.write_headers(session))
    assert took.status_code == 200
    resp = await _join(api, session, drop)
    assert (resp.status_code, resp.json()["code"]) == (409, "ON_BREAK")
    assert resp.json()["breakUntil"] == took.json()["breakUntil"] == (await api.me(session))["breakUntil"]
    assert (await _footprint(api.engine, await api.user_id(session)))["registrations"] == 0


async def test_on_break_user_can_still_leave(api: ApiRig) -> None:
    session = await api.consented_session()
    drop = await api.scheduled_drop(entry_fee_santim=0)
    await _join(api, session, drop)
    await api.client.post("/v1/me/break", json={"duration": "24h"}, headers=api.write_headers(session))
    assert (await _leave(api, session, drop)).status_code == 204


# ------------------------------------------------------------------ consent, outbox, invariants
async def test_join_and_leave_before_consent_403(api: ApiRig) -> None:
    session = await api.login()
    drop = await api.scheduled_drop(entry_fee_santim=0)
    for resp in (await _join(api, session, drop), await _leave(api, session, drop)):
        assert (resp.status_code, resp.json()["code"]) == (403, "CONSENT_REQUIRED")
    no_token = await api.client.post(
        f"/v1/drops/{drop}/registrations", headers={"Idempotency-Key": str(uuid.uuid4())}
    )
    assert no_token.status_code == 401
    no_key = await api.client.post(f"/v1/drops/{drop}/registrations", headers=api.bearer(session))
    assert no_key.status_code in (403, 422)


@pytest.mark.usefixtures("paid_flags_on")
async def test_join_writes_registered_event(api: ApiRig, ws_schema: dict[str, Any]) -> None:
    a, b = await api.consented_session(), await api.consented_session("251911000002")
    for s in (a, b):
        await api.fund(s, 5000)
    drop = await api.scheduled_drop(entry_fee_santim=FEE)
    await _join(api, a, drop)
    await _join(api, b, drop)
    events = await _registered_events(api.engine, drop)
    assert events == [
        {"type": "registered", "dropId": str(drop), "seq": 0, "registeredCount": 1},
        {"type": "registered", "dropId": str(drop), "seq": 0, "registeredCount": 2},
    ]
    # what the gateway (B08) sends: the payload plus serverTime, a valid WS `registered` message
    validator = Draft202012Validator(ws_schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    for event in events:
        message = {**event, "serverTime": "2026-12-01T17:00:12.345Z"}
        assert not list(validator.iter_errors(message)), message


@pytest.mark.usefixtures("paid_flags_on")
async def test_invariants_clean_after_joins_and_leaves(api: ApiRig, readonly_engine: AsyncEngine) -> None:
    paid = await api.scheduled_drop(entry_fee_santim=FEE)
    free = await api.scheduled_drop(entry_fee_santim=0)
    for i in range(4):
        s = await api.consented_session(f"25191100010{i}")
        await api.fund(s, 3000)
        assert (await _join(api, s, paid)).status_code == 201
        assert (await _join(api, s, free)).status_code == 201
        if i % 2:
            assert (await _leave(api, s, free)).status_code == 204
    async with snapshot(readonly_engine) as conn:
        assert await check_all(conn) == []
