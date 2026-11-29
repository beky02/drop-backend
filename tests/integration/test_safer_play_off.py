"""B20c: safer play off (ADR-021 §3; plan §2 criteria 1–4 and 6), each against safer play on.

While `SAFER_PLAY_ENABLED` is off a join and a bid check no daily or monthly limit and no break (never
`LIMIT_REACHED_*` or `ON_BREAK`), the spend is still counted in `spend_counters`, `EXCLUDED` still answers,
and `PUT /me/limits` and `POST /me/break` answer 409 `FLAG_OFF` writing nothing. With it on, today's rules
(B04, B06).

Breaks and exclusions are written by the superuser (`tests._notify.restrict`, 7 days), low limits by the app's
role, as the join suite does: no API call sets them, so no other rule is involved.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import structlog
from sqlalchemy import text

from app.core.fees import DEFAULT_LADDER_SANTIM
from app.core.limits import addis_day_key, addis_month_key
from app.core.money import Santim
from app.modules.limits.interface import EffectiveLimits, charge_counters, give_back_counters
from app.shared.db import db_now_ms, snapshot, tx
from app.shared.outbox import user_topic
from tests._api import ApiRig
from tests._bidders import Bidder, live_drop, make_bidders, post_bid
from tests._claims import claims_rig
from tests._db import DbUrls
from tests._keys import KeySet
from tests._notify import restrict

pytestmark = pytest.mark.slow

FEE = 1_000  # ETB 10, the entry fee
LOW = 100  # ETB 1: a daily limit any fee here goes over
FUNDS = 50_000  # make_bidders' balance
GIVE_BACK_WARNINGS = {"limits.give_back_clipped", "limits.give_back_missing_counter"}
BOTH = pytest.mark.parametrize("rig", [False, True], indirect=True, ids=["safer_off", "safer_on"])


@pytest.fixture
async def rig(
    request: pytest.FixtureRequest, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    """Paid bidding ON (`claims_rig`), `SAFER_PLAY_ENABLED` from the indirect parameter (default off)."""
    safer_play = bool(getattr(request, "param", False))
    async with claims_rig(clean_db, telebirr_keys, redis_url, safer_play_enabled=safer_play) as api:
        yield api


def _on(rig: ApiRig) -> bool:
    return rig.settings.safer_play_enabled


async def _player(rig: ApiRig, drop: uuid.UUID | None = None, *, acknowledged: bool = True) -> Bidder:
    [who] = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, drop, 1, acknowledged=acknowledged)
    return who


async def _low_limit(rig: ApiRig, user: uuid.UUID) -> None:
    async with tx(rig.engine) as conn:
        await conn.execute(
            text(
                "INSERT INTO user_limits (user_id, daily_limit_santim, monthly_limit_santim) "
                "VALUES (:u, :d, 200000)"
            ),
            {"u": user, "d": LOW},
        )


async def _join(rig: ApiRig, who: Bidder, drop: uuid.UUID, key: uuid.UUID | None = None) -> httpx.Response:
    return await rig.client.post(f"/v1/drops/{drop}/registrations", headers=who.headers(key))


async def _counters(rig: ApiRig, user: uuid.UUID) -> tuple[int, int]:
    """Today's and this month's spend (Addis periods, at the DB clock); 0 for a missing row."""
    async with snapshot(rig.engine) as conn:
        now = await db_now_ms(conn)
        day, month = addis_day_key(now), addis_month_key(now)
        result = await conn.execute(
            text("SELECT period, spent_santim FROM spend_counters WHERE user_id = :u"), {"u": user}
        )
        rows: dict[str, int] = {str(period): int(spent) for period, spent in result}
    return rows.get(day, 0), rows.get(month, 0)


async def _registered(rig: ApiRig, drop: uuid.UUID, user: uuid.UUID) -> bool:
    async with snapshot(rig.engine) as conn:
        found = await conn.scalar(
            text(
                "SELECT count(*) FROM registrations WHERE drop_id = :d AND user_id = :u AND status = 'ACTIVE'"
            ),
            {"d": drop, "u": user},
        )
    return bool(found)


async def _last_you(rig: ApiRig, user: uuid.UUID) -> dict[str, Any]:
    async with snapshot(rig.engine) as conn:
        payload = await conn.scalar(
            text("SELECT payload FROM outbox WHERE topic = :t ORDER BY id DESC LIMIT 1"),
            {"t": user_topic(user)},
        )
    assert isinstance(payload, dict)
    return payload


def _code(resp: httpx.Response) -> tuple[int, str]:
    return resp.status_code, resp.json().get("code", "")


async def _money(rig: ApiRig, user: uuid.UUID) -> tuple[int, list[tuple[str, int]]]:
    """The balance and the user's spend debits (type, amount) in order (the ledger behind the counters)."""
    async with snapshot(rig.engine) as conn:
        balance = await conn.scalar(
            text("SELECT balance_santim FROM wallets WHERE user_id = :u"), {"u": user}
        )
        rows = await conn.execute(
            text(
                "SELECT type, amount_santim FROM ledger_entries WHERE user_id = :u "
                "AND type IN ('ENTRY_FEE_DEBIT', 'BID_DEBIT') ORDER BY created_at, id"
            ),
            {"u": user},
        )
        debits = [(str(t), int(a)) for t, a in rows]
    return int(balance or 0), debits


# ---------------------------------------------------------------- criterion 1: the join
@BOTH
async def test_join_on_a_break_registers_and_counts(rig: ApiRig, clean_db: DbUrls) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    who = await _player(rig)
    await restrict(clean_db.admin, who.user_id, "break_until")
    resp = await _join(rig, who, drop)
    if _on(rig):
        assert _code(resp) == (409, "ON_BREAK") and "breakUntil" in resp.json()
        assert not await _registered(rig, drop, who.user_id)
        assert await _counters(rig, who.user_id) == (0, 0)
    else:
        assert resp.status_code == 201, resp.text
        assert await _registered(rig, drop, who.user_id)
        assert await _counters(rig, who.user_id) == (FEE, FEE)  # counted while off
        assert await _money(rig, who.user_id) == (FUNDS - FEE, [("ENTRY_FEE_DEBIT", -FEE)])


@BOTH
async def test_join_over_the_limit_registers_and_counts(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    who = await _player(rig)
    await _low_limit(rig, who.user_id)
    key = uuid.uuid4()
    resp = await _join(rig, who, drop, key)
    if _on(rig):
        assert _code(resp) == (409, "LIMIT_REACHED_DAILY")
        assert await _counters(rig, who.user_id) == (0, 0)  # the charge given back
        assert await _money(rig, who.user_id) == (FUNDS, [])
        return
    assert resp.status_code == 201, resp.text
    assert resp.json()["balanceAfterSantim"] == FUNDS - FEE
    again = await _join(rig, who, drop, key)  # a same-key replay: the stored 201, nothing booked again
    assert (again.status_code, again.json()) == (201, resp.json())
    assert await _counters(rig, who.user_id) == (FEE, FEE)
    assert await _money(rig, who.user_id) == (FUNDS - FEE, [("ENTRY_FEE_DEBIT", -FEE)])


# ---------------------------------------------------------------- criterion 2: the bid
@BOTH
async def test_bid_on_a_break_is_accepted_and_counts(rig: ApiRig, clean_db: DbUrls) -> None:
    drop = await live_drop(rig.engine)
    who = await _player(rig, drop)
    await restrict(clean_db.admin, who.user_id, "break_until")
    resp = await post_bid(rig.client, who, drop, 1)
    fee = DEFAULT_LADDER_SANTIM[0]
    if _on(rig):
        assert _code(resp) == (409, "ON_BREAK")
        assert await _counters(rig, who.user_id) == (0, 0)
        return
    assert resp.status_code == 201, resp.text
    assert await _counters(rig, who.user_id) == (fee, fee)
    assert await _money(rig, who.user_id) == (FUNDS - fee, [("BID_DEBIT", -fee)])
    you = await _last_you(rig, who.user_id)  # the bidder's own `you` (plan D8): the break still running
    me = (await rig.client.get("/v1/me", headers={"Authorization": f"Bearer {who.token}"})).json()
    assert you["type"] == "you" and you["isLeader"] is True
    assert you["breakUntil"] is not None and you["breakUntil"] == me["breakUntil"]
    assert you["todaySpentSantim"] == fee and you["dailyLimitSantim"] > 0  # the limit fields stay


@BOTH
async def test_bid_over_the_limit_is_accepted_and_counts(rig: ApiRig) -> None:
    drop = await live_drop(rig.engine)
    who = await _player(rig, drop)
    await _low_limit(rig, who.user_id)
    fee = DEFAULT_LADDER_SANTIM[0]
    assert fee > LOW  # the first fee alone goes over the daily limit
    key = uuid.uuid4()
    resp = await post_bid(rig.client, who, drop, 1, key=key)
    if _on(rig):
        assert _code(resp) == (409, "LIMIT_REACHED_DAILY")
        assert await _counters(rig, who.user_id) == (0, 0)
        assert await _money(rig, who.user_id) == (FUNDS, [])
        return
    assert resp.status_code == 201, resp.text
    assert resp.json()["balanceAfterSantim"] == FUNDS - fee
    again = await post_bid(rig.client, who, drop, 1, key=key)  # the key's first decision is final
    assert (again.status_code, again.json()) == (201, resp.json())
    assert await _counters(rig, who.user_id) == (fee, fee)
    assert await _money(rig, who.user_id) == (FUNDS - fee, [("BID_DEBIT", -fee)])
    you = await _last_you(rig, who.user_id)
    assert you["dailyLimitSantim"] == LOW and you["todaySpentSantim"] == fee  # over it, shown as stored


@BOTH
async def test_insufficient_funds_still_answers_while_off(rig: ApiRig) -> None:
    """Only the limits and the break stop checking: a join the balance can't pay is refused either way."""
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    [poor] = await make_bidders(rig.engine, rig.jwt_keys, rig.settings, None, 1, balance_santim=FEE - 1)
    resp = await _join(rig, poor, drop)
    assert _code(resp) == (409, "INSUFFICIENT_FUNDS") and resp.json()["shortfallSantim"] == 1
    assert await _counters(rig, poor.user_id) == (0, 0)


# ---------------------------------------------------------------- criterion 3: EXCLUDED stays
@BOTH
async def test_excluded_still_answers_while_off(rig: ApiRig, clean_db: DbUrls) -> None:
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    bid_drop = await live_drop(rig.engine)
    ticked, unticked = await _player(rig), await _player(rig, acknowledged=False)
    member = await _player(rig, bid_drop)
    for who in (ticked, unticked, member):
        await restrict(clean_db.admin, who.user_id, "break_until")
        await restrict(clean_db.admin, who.user_id, "excluded_until")
    assert _code(await _join(rig, ticked, drop)) == (409, "EXCLUDED")  # the locked check (step 5)
    assert _code(await _join(rig, unticked, drop)) == (409, "EXCLUDED")  # before the drop lock (1d)
    assert _code(await post_bid(rig.client, member, bid_drop, 1)) == (409, "EXCLUDED")
    for who in (ticked, unticked, member):
        assert await _counters(rig, who.user_id) == (0, 0)


@BOTH
async def test_an_unticked_join_on_a_break_asks_for_the_tick_while_off(rig: ApiRig, clean_db: DbUrls) -> None:
    """The pre-lock check (1d): off, a break doesn't answer, so the tick's 409 does (nothing written)."""
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    who = await _player(rig, acknowledged=False)
    await restrict(clean_db.admin, who.user_id, "break_until")
    expected = "ON_BREAK" if _on(rig) else "ENTRY_FEE_ACK_REQUIRED"
    assert _code(await _join(rig, who, drop)) == (409, expected)
    assert not await _registered(rig, drop, who.user_id)


# ---------------------------------------------------------------- criterion 4: the settings routes
ROUTES = (("PUT", "/v1/me/limits", {"dailyLimitSantim": 200}), ("POST", "/v1/me/break", {"duration": "24h"}))


async def _written(rig: ApiRig, user: uuid.UUID) -> dict[str, int]:
    async with snapshot(rig.engine) as conn:

        async def n(sql: str) -> int:
            return int(await conn.scalar(text(sql), {"u": user}) or 0)

        return {
            "user_limits": await n("SELECT count(*) FROM user_limits WHERE user_id = :u"),
            "keys": await n("SELECT count(*) FROM idempotency_keys WHERE user_id = :u"),
            "audit": await n(
                "SELECT count(*) FROM audit_log WHERE entity = 'user_limits' AND entity_id = :u"
            ),
        }


@BOTH
@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=["limits", "break"])
async def test_settings_routes_answer_flag_off_and_write_nothing(
    rig: ApiRig, method: str, path: str, body: dict[str, Any]
) -> None:
    who = await _player(rig)
    resp = await rig.client.request(method, path, json=body, headers=who.headers())
    if _on(rig):  # the same queries find what an accepted request writes
        assert resp.status_code == 200, resp.text
        assert await _written(rig, who.user_id) == {"user_limits": 1, "keys": 1, "audit": 1}
        return
    assert _code(resp) == (409, "FLAG_OFF")
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert resp.json()["detail"] == "safer play is switched off"
    assert await _written(rig, who.user_id) == {"user_limits": 0, "keys": 0, "audit": 0}


@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=["limits", "break"])
async def test_a_response_stored_while_on_replays_while_off(
    clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str, method: str, path: str, body: dict[str, Any]
) -> None:
    """Rule 5: a key's stored answer stands after a restart with the setting off; a new key gets the 409."""
    key = uuid.uuid4()
    async with claims_rig(clean_db, telebirr_keys, redis_url, safer_play_enabled=True) as on:
        who = await _player(on)
        first = await on.client.request(method, path, json=body, headers=who.headers(key))
        assert first.status_code == 200, first.text
        before = await _written(on, who.user_id)
        assert before == {"user_limits": 1, "keys": 1, "audit": 1}
    async with claims_rig(clean_db, telebirr_keys, redis_url, safer_play_enabled=False) as off:
        again = await off.client.request(method, path, json=body, headers=who.headers(key))
        assert (again.status_code, again.json()) == (200, first.json())
        assert _code(await off.client.request(method, path, json=body, headers=who.headers())) == (
            409,
            "FLAG_OFF",
        )
        other = {"dailyLimitSantim": 150} if "limits" in path else {"duration": "7d"}
        reused = await off.client.request(method, path, json=other, headers=who.headers(key))
        assert _code(reused) == (422, "VALIDATION")  # the replay check answers before the 409, as when on
        assert await _written(off, who.user_id) == before


# ---------------------------------------------------------------- criterion 6: counted, then given back
async def test_counters_count_over_the_limit_and_give_back_while_off(rig: ApiRig) -> None:
    """Off, `charge_counters` charges both rows in full over the limit and raises nothing; a refund's
    `give_back_counters` then takes it all back (no clip: the history is whole)."""
    who = await _player(rig)
    tight = EffectiveLimits(Santim(LOW), Santim(LOW))
    async with tx(rig.engine) as conn:
        now = await db_now_ms(conn)
        spent = await charge_counters(conn, who.user_id, Santim(FEE), now, limits=tight, safer_play=False)
        again = await charge_counters(conn, who.user_id, Santim(FEE), now, limits=tight, safer_play=False)
    assert (spent.today_spent_santim, spent.month_spent_santim) == (FEE, FEE)
    assert (again.today_spent_santim, again.daily_limit_santim) == (2 * FEE, LOW)  # the limit still reported
    assert await _counters(rig, who.user_id) == (2 * FEE, 2 * FEE)
    with structlog.testing.capture_logs() as logs:
        async with tx(rig.engine) as conn:
            await give_back_counters(conn, who.user_id, Santim(FEE), now)
        assert await _counters(rig, who.user_id) == (FEE, FEE)  # each refund takes back its own charge
        async with tx(rig.engine) as conn:
            await give_back_counters(conn, who.user_id, Santim(FEE), now)
    assert await _counters(rig, who.user_id) == (0, 0)
    assert not GIVE_BACK_WARNINGS & {e["event"] for e in logs}  # no clip, no missing row


async def test_a_cancel_gives_everything_back_while_off(rig: ApiRig) -> None:
    """The real refund path (two admins cancel, `wallet.refund_spend`) after an entry fee and a bid that both
    went over the limit while off: every debit refunded exactly, the balance whole, the counters back to 0."""
    drop = await live_drop(rig.engine, entry_fee_santim=FEE)
    who = await _player(rig)
    await _low_limit(rig, who.user_id)
    assert (await _join(rig, who, drop)).status_code == 201
    bid = await post_bid(rig.client, who, drop, 1)
    assert bid.status_code == 201, bid.text
    fee = DEFAULT_LADDER_SANTIM[0]
    assert await _counters(rig, who.user_id) == (FEE + fee, FEE + fee)
    with structlog.testing.capture_logs() as logs:
        done = await rig.two_admins(drop, "cancel", reason="the supplier could not deliver")
    assert done["status"] == "CANCELLED"
    async with snapshot(rig.engine) as conn:
        unmatched = await conn.scalar(
            text(
                "SELECT count(*) FROM ledger_entries o LEFT JOIN ledger_entries r "
                "ON r.reverses_entry_id = o.id AND r.user_id = o.user_id "
                "AND r.amount_santim = -o.amount_santim "
                "WHERE o.user_id = :u AND o.type IN ('ENTRY_FEE_DEBIT', 'BID_DEBIT') AND r.id IS NULL"
            ),
            {"u": who.user_id},
        )
    assert unmatched == 0  # each debit has its exact refund
    assert (await _money(rig, who.user_id))[0] == FUNDS
    assert await _counters(rig, who.user_id) == (0, 0)
    assert not GIVE_BACK_WARNINGS & {e["event"] for e in logs}
