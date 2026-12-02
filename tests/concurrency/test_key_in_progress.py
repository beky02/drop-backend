"""B21e (request 020): a repeat while its key's first request still runs answers 503 at once, on the account's
and the admin's keyed routes (`idempotency.lock_key_nowait`).

- **Criterion 1–2, per route** (19 paths in five families; B23c's photo consent the 18th, B25's postpone the
  19th, its request and its approval): the first request
  is held inside its transaction, after its key, by a holder connection (the global audit lock, or the row the
  route locks after the key), and seen waiting in `pg_locks`. The repeat with the same key answers 503 +
  `Retry-After: 1` with the key's own detail while the first still waits: nothing of it is stored. The holder
  lets go; the first completes; a third send gets the first's stored response.
- **Criterion 2, a failed first:** the first is cancelled while held (500, rolled back): the repeat afterwards
  is decided afresh and stored once.
- **Criterion 3, the live join** (BACKLOG B20b row): a same-key consent or preferences write holds the key; a
  ticked live join with that key waits for it before the drop row, so the drop stays free and another player's
  bid goes through meanwhile. The other way round, the join holds the key (its waiting `lock_key`, the same
  lock space): the write answers 503 at once.

- **B21h part A, the sign-in and the sign-up** (spec scope 2, D2): their own in-progress rule, the number's or
  the token's row `FOR UPDATE NOWAIT` (pinned in tests/unit/auth/): the first is held after that row, the
  same-key repeat answers 503 + `Retry-After: 1` at once with nothing counted or written, the first
  completes, and a third send is B16's replay (a fresh session or sign-up token, the first family `REPLAYED`,
  the replay state HMACs with the code or token, nothing in the key tables), never a stored response. After a
  failed first the code or token is still usable: decided afresh.
- **Safer play off** (BACKLOG B21h row 4): `PUT /me/limits` and `POST /me/break` take the key first on the off
  branch too: the first is held at its replay read after the key, the repeat answers `KeyBusy`, never 409.

No clock read or deadline here (B13a): "at once" is shown by outcome. The repeat is answered while the first
is still waiting on the holder, with `KEY_IN_PROGRESS`, never the 2 s `lock_timeout`'s "busy, retry shortly" a
wait would end in. On the sign-in routes the 503's detail is that shared "busy" text (their NOWAIT row lock
ends in the shared handler), so there it is the first still waiting when the repeat is answered: it started
waiting first, under the same timeout, so a repeat that had waited would have outlived it. The waits are
counted in `pg_locks` by iterations, bounded on the server by that timeout.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.modules.audit.interface import AUDIT_LOCK_KEY
from app.modules.auth.hashing import AuthHasher
from app.shared.db import tx
from app.shared.idempotency import IDEMPOTENCY_LOCK_NS, KEY_IN_PROGRESS, Scope, request_hash
from app.shared.ids import uuid7
from tests._api import E164, ApiRig, start_api, stop_api
from tests._bidders import Bidder, live_drop, make_bidders, post_bid
from tests._claims import PHONE, SLOT, awarded_drop, claim
from tests._db import ADMIN_A, ADMIN_B, DbUrls
from tests._keys import KeySet
from tests._signup import signup, signup_body, signup_token
from tests.contract.test_b04_responses_match_contract import check
from tools.admin_token import DEV_ADMIN_ID

pytestmark = pytest.mark.slow

Send = Callable[[uuid.UUID], Coroutine[Any, Any, httpx.Response]]
AUDIT_HOLD = ("SELECT pg_advisory_xact_lock(:k)", {"k": AUDIT_LOCK_KEY})  # every audited write waits on it


@dataclass(frozen=True)
class Prepared:
    """One keyed route, ready: `send(key)` sends the same request with `key`; the holder runs `hold` to stop
    the first inside its transaction after its key; `op` is the contract operation."""

    send: Send
    hold: tuple[str, dict[str, Any]]
    op: tuple[str, str]
    status: int
    owner: uuid.UUID
    scope: Scope = "user"


Prepare = Callable[[ApiRig], Awaitable[Prepared]]


# ---------------------------------------------------------------- helpers
async def _waiters(engine: AsyncEngine) -> int:
    async with engine.connect() as probe:
        return int(
            (
                await probe.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE NOT granted "
                        "AND locktype IN ('tuple', 'transactionid', 'relation', 'advisory') "
                        "AND (database IS NULL "
                        "OR database = (SELECT oid FROM pg_database WHERE datname = current_database()))"
                    )
                )
            ).scalar_one()
        )


async def _until_waiting(engine: AsyncEngine, n: int = 1) -> None:
    for _ in range(100):  # each wait is bounded on the server side (2 s lock_timeout)
        if await _waiters(engine) >= n:
            return
        await asyncio.sleep(0.01)
    pytest.fail(f"never saw {n} request(s) waiting on the holder's locks")


async def _hold(holder: AsyncConnection, hold: tuple[str, dict[str, Any]]) -> None:
    await holder.execute(text(hold[0]), hold[1])


async def _key_rows(engine: AsyncEngine, prep: Prepared, key: uuid.UUID) -> int:
    table, owner = (
        ("idempotency_keys", "user_id") if prep.scope == "user" else ("admin_idempotency_keys", "admin_id")
    )
    async with engine.connect() as conn:
        sql = f"SELECT count(*) FROM {table} WHERE {owner} = :o AND key = :k"  # two fixed names
        return int((await conn.execute(text(sql), {"o": prep.owner, "k": str(key)})).scalar_one())


def _answer(resp: httpx.Response) -> tuple[int, Any]:
    return resp.status_code, (resp.json() if resp.content else None)


def _assert_key_busy(resp: httpx.Response, contract: dict[str, Any], op: tuple[str, str]) -> None:
    assert resp.status_code == 503, resp.text
    assert resp.headers["retry-after"] == "1"
    body = resp.json()
    assert (body["code"], body["detail"]) == ("INTERNAL", KEY_IN_PROGRESS), body  # not a lock wait's "busy"
    check(contract, op[0], op[1], resp)


async def _one(api: ApiRig, prefix: str = "Keyed", **kwargs: Any) -> Bidder:
    (who,) = await make_bidders(api.engine, api.jwt_keys, api.settings, None, 1, prefix=prefix, **kwargs)
    return who


def _user_row(user_id: uuid.UUID) -> tuple[str, dict[str, Any]]:
    return "SELECT 1 FROM users WHERE id = :u FOR UPDATE", {"u": user_id}


def _drop_row(drop_id: uuid.UUID) -> tuple[str, dict[str, Any]]:
    return "SELECT 1 FROM drops WHERE id = :d FOR UPDATE", {"d": drop_id}


# ---------------------------------------------------------------- the routes (criterion 1's families)
async def _consent(api: ApiRig) -> Prepared:
    session = await api.login("251911000501")  # not consented yet: the consent is recorded and audited
    user_id = await api.user_id(session)
    body = {"version": api.settings.consent_version, "isAdult": True}

    async def send(key: uuid.UUID) -> httpx.Response:
        return await api.client.post("/v1/me/consent", json=body, headers=api.write_headers(session, key))

    return Prepared(send, AUDIT_HOLD, ("POST", "/me/consent"), 204, user_id)


def _user_write(method: str, path: str, body: dict[str, Any], status: int = 200) -> Prepare:
    async def prepare(api: ApiRig) -> Prepared:
        who = await _one(api)

        async def send(key: uuid.UUID) -> httpx.Response:
            return await api.client.request(method, f"/v1{path}", json=body, headers=who.headers(key))

        return Prepared(send, AUDIT_HOLD, (method, path), status, who.user_id)

    return prepare


async def _notifications_read(api: ApiRig) -> Prepared:
    who = await _one(api)
    row, ref = uuid7(), uuid7()
    async with tx(api.engine) as conn:
        await conn.execute(
            text(
                "INSERT INTO inbox_notifications (id, user_id, drop_id, type, ref_id, params, seq) "
                "VALUES (:id, :u, :d, 'PRIZE_WAITING', :d, CAST('{}' AS jsonb), NULL)"
            ),
            {"id": row, "u": who.user_id, "d": ref},
        )

    async def send(key: uuid.UUID) -> httpx.Response:
        return await api.client.post(
            "/v1/me/notifications/read", json={"ids": [str(row)]}, headers=who.headers(key)
        )

    hold = ("SELECT 1 FROM inbox_notifications WHERE id = :n FOR UPDATE", {"n": row})
    return Prepared(send, hold, ("POST", "/me/notifications/read"), 204, who.user_id)


async def _support(api: ApiRig) -> Prepared:
    who = await _one(api)
    body = {"category": "OTHER", "message": "the app froze on the live screen"}

    async def send(key: uuid.UUID) -> httpx.Response:
        return await api.client.post("/v1/support/cases", json=body, headers=who.headers(key))

    # no audit row (personal data): the case's foreign key on `users` waits for the holder's row lock
    return Prepared(send, _user_row(who.user_id), ("POST", "/support/cases"), 201, who.user_id)


def _claims(kind: str) -> Prepare:
    """A winner's claim, callback or photo consent (B23c), or the desk's attempt or patch, on an AWARDED drop:
    the claim flow locks the drop row first (rule 3), which the holder holds (the drop has ended: nothing else
    needs it)."""

    async def prepare(api: ApiRig) -> Prepared:
        won = await awarded_drop(api, losers=0, prefix=f"Won{kind}")
        if kind not in ("claim", "photo-consent"):  # the consent needs no claim (B23c: any time)
            assert (await claim(api, won)).status_code == 200
        if kind == "patch":
            reached = await api.client.post(
                f"/v1/admin/claims/{won.drop_id}/attempts",
                json={"outcome": "REACHED"},
                headers=api.admin_headers("OPS"),
            )
            assert reached.status_code == 200, reached.text

        async def send(key: uuid.UUID) -> httpx.Response:
            if kind == "claim":
                return await api.client.post(
                    won.url("/claim"), json={"contactPhone": PHONE}, headers=won.winner.headers(key)
                )
            if kind == "callback":
                return await api.client.post(won.url("/callback"), headers=won.winner.headers(key))
            if kind == "photo-consent":
                return await api.client.put(
                    won.url("/photo-consent"), json={"show": True}, headers=won.winner.headers(key)
                )
            if kind == "attempt":
                return await api.client.post(
                    f"/v1/admin/claims/{won.drop_id}/attempts",
                    json={"outcome": "NO_ANSWER"},
                    headers=api.admin_headers("OPS", key=key),
                )
            return await api.client.patch(
                f"/v1/admin/claims/{won.drop_id}",
                json={"status": "DELIVERY_AGREED", "agreedSlot": SLOT},
                headers=api.admin_headers("OPS", key=key),
            )

        ops = {
            "claim": ("POST", "/awards/{dropId}/claim"),
            "callback": ("POST", "/awards/{dropId}/callback"),
            "photo-consent": ("PUT", "/awards/{dropId}/photo-consent"),
            "attempt": ("POST", "/admin/claims/{dropId}/attempts"),
            "patch": ("PATCH", "/admin/claims/{dropId}"),
        }
        if kind in ("claim", "callback", "photo-consent"):
            return Prepared(send, _drop_row(won.drop_id), ops[kind], 200, won.winner.user_id)
        return Prepared(send, _drop_row(won.drop_id), ops[kind], 200, DEV_ADMIN_ID, "admin")

    return prepare


async def _admin_create(api: ApiRig) -> Prepared:
    body = await api.drop_body()

    async def send(key: uuid.UUID) -> httpx.Response:
        return await api.client.post("/v1/admin/drops", json=body, headers=api.admin_headers("OPS", key=key))

    return Prepared(send, AUDIT_HOLD, ("POST", "/admin/drops"), 201, DEV_ADMIN_ID, "admin")


async def _admin_product(api: ApiRig) -> Prepared:
    """B29: the product create holds its key, then waits on the audit lock, as the drop create."""
    body = {
        "name": "Key test phone",
        "condition": "NEW",
        "category": "PHONE",
        "costSantim": 100_000,
        "images": ["https://cdn.example.et/k.webp"],
    }

    async def send(key: uuid.UUID) -> httpx.Response:
        return await api.client.post(
            "/v1/admin/products", json=body, headers=api.admin_headers("OPS", key=key)
        )

    return Prepared(send, AUDIT_HOLD, ("POST", "/admin/products"), 201, DEV_ADMIN_ID, "admin")


async def _admin_publish(api: ApiRig) -> Prepared:
    draft = uuid.UUID((await api.create_drop())["id"])

    async def send(key: uuid.UUID) -> httpx.Response:
        return await api.client.post(
            f"/v1/admin/drops/{draft}/publish",
            json={"reason": "scheduled by the test"},
            headers=api.admin_headers("OPS", key=key),
        )

    op = ("POST", "/admin/drops/{dropId}/{action}")
    return Prepared(send, _drop_row(draft), op, 200, DEV_ADMIN_ID, "admin")


async def _admin_request(api: ApiRig) -> Prepared:
    drop = await live_drop(api.engine)

    async def send(key: uuid.UUID) -> httpx.Response:
        return await api.command(drop, "pause", key=key)  # admin A asks; nothing about the drop changes yet

    op = ("POST", "/admin/drops/{dropId}/{action}")
    return Prepared(send, AUDIT_HOLD, op, 202, ADMIN_A, "admin")


async def _admin_approve(api: ApiRig) -> Prepared:
    drop = await live_drop(api.engine)
    asked = await api.command(drop, "pause", sub=ADMIN_A)
    assert asked.status_code == 202, asked.text
    approval = asked.json()["approvalId"]

    async def send(key: uuid.UUID) -> httpx.Response:
        return await api.command(
            drop, "pause", reason="approved by the second admin", approval_id=approval, sub=ADMIN_B, key=key
        )

    op = ("POST", "/admin/drops/{dropId}/{action}")
    return Prepared(send, _drop_row(drop), op, 200, ADMIN_B, "admin")


async def _later_start(api: ApiRig, drop: uuid.UUID) -> datetime:
    async with api.engine.connect() as conn:
        sql = text("SELECT start_at FROM drops WHERE id = :d")
        start: datetime = (await conn.execute(sql, {"d": drop})).scalar_one()
    return start + timedelta(days=1)


POSTPONE_OP = ("POST", "/admin/drops/{dropId}/postpone")


async def _admin_postpone_request(api: ApiRig) -> Prepared:
    """B25 (B21e contract-keeper MINOR 3): the postpone's request holds its key first, then the audit lock."""
    drop = await api.scheduled_drop()
    start = await _later_start(api, drop)

    async def send(key: uuid.UUID) -> httpx.Response:
        return await api.postpone(drop, start, sub=ADMIN_A, key=key)

    return Prepared(send, AUDIT_HOLD, POSTPONE_OP, 202, ADMIN_A, "admin")


async def _admin_postpone_approve(api: ApiRig) -> Prepared:
    """B25: the approval holds its key first, then the drop row (`FOR UPDATE`), then the approval's."""
    drop = await api.scheduled_drop()
    start = await _later_start(api, drop)
    asked = await api.postpone(drop, start, sub=ADMIN_A)
    assert asked.status_code == 202, asked.text
    approval = asked.json()["approvalId"]

    async def send(key: uuid.UUID) -> httpx.Response:
        return await api.postpone(
            drop, start, reason="approved by the second admin", approval_id=approval, sub=ADMIN_B, key=key
        )

    return Prepared(send, _drop_row(drop), POSTPONE_OP, 200, ADMIN_B, "admin")


def _admin_user(kind: str) -> Prepare:
    async def prepare(api: ApiRig) -> Prepared:
        who = await _one(api, balance_santim=0)

        async def send(key: uuid.UUID) -> httpx.Response:
            if kind == "test-credit":
                return await api.client.post(
                    f"/v1/admin/users/{who.user_id}/test-credit",
                    json={"amountSantim": 5000, "reason": "demo account for the pilot"},
                    headers=api.admin_headers("OPS", key=key),
                )
            return await api.client.post(
                f"/v1/admin/users/{who.user_id}/sessions/revoke",
                json={"reason": "the phone was lost"},
                headers=api.admin_headers("SUPPORT", key=key),
            )

        op = ("POST", f"/admin/users/{{userId}}/{kind}")
        if kind == "sessions/revoke":
            return Prepared(send, AUDIT_HOLD, op, 204, DEV_ADMIN_ID, "admin")
        return Prepared(send, AUDIT_HOLD, op, 200, DEV_ADMIN_ID, "admin")

    return prepare


CASES: dict[str, Prepare] = {  # the users, limits, support, claims and admin families
    "consent": _consent,
    "preferences": _user_write("PATCH", "/me/preferences", {"showMaskedPhone": True}),
    "handle": _user_write("PATCH", "/me/handle", {"handle": "Renamed_21e"}),
    "notifications-read": _notifications_read,
    "limits": _user_write("PUT", "/me/limits", {"dailyLimitSantim": 10_000}),
    "break": _user_write("POST", "/me/break", {"duration": "24h"}),
    "support": _support,
    "claim": _claims("claim"),
    "callback": _claims("callback"),
    "photo-consent": _claims("photo-consent"),  # B23c (B21e contract-keeper MINOR 3)
    "admin-create": _admin_create,
    "admin-product": _admin_product,  # B29
    "admin-publish": _admin_publish,
    "admin-pause-request": _admin_request,
    "admin-pause-approve": _admin_approve,
    "admin-postpone-request": _admin_postpone_request,  # B25
    "admin-postpone-approve": _admin_postpone_approve,
    "admin-claim-attempt": _claims("attempt"),
    "admin-claim-patch": _claims("patch"),
    "admin-test-credit": _admin_user("test-credit"),
    "admin-sessions-revoke": _admin_user("sessions/revoke"),
}


# ---------------------------------------------------------------- criteria 1 and 2
@pytest.mark.usefixtures("paid_flags_on")  # the claims cases bid their way to an award
@pytest.mark.parametrize("case", list(CASES))
async def test_a_repeat_while_the_first_runs_is_503_at_once(
    api: ApiRig, contract: dict[str, Any], case: str
) -> None:
    prep = await CASES[case](api)
    key = uuid.uuid4()
    async with api.engine.connect() as holder:
        await _hold(holder, prep.hold)
        first = asyncio.create_task(prep.send(key))
        await _until_waiting(api.engine)  # the first holds its key and waits on the holder
        repeat = await prep.send(key)
        assert not first.done()  # answered while the first still runs: it didn't wait for it
        _assert_key_busy(repeat, contract, prep.op)
        assert await _key_rows(api.engine, prep, key) == 0  # nothing committed by the repeat
        await holder.rollback()
    done = await first
    assert done.status_code == prep.status, done.text  # the first went on and completed
    again = await prep.send(key)
    assert _answer(again) == _answer(done)  # after the first committed: its stored response
    assert await _key_rows(api.engine, prep, key) == 1


async def _cancel_waiting(engine: AsyncEngine) -> None:
    """Cancel the one request waiting on the holder's lock, advisory or a row's (its statement fails with
    57014). Only a backend of this database: a `transactionid` wait names no database (concurrency NIT 1)."""
    async with engine.connect() as conn:
        waiting = text(
            "SELECT DISTINCT l.pid FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
            "WHERE NOT l.granted AND l.locktype IN ('tuple', 'transactionid', 'relation', 'advisory') "
            "AND l.pid <> pg_backend_pid() AND a.datname = current_database()"
        )
        pids = (await conn.execute(waiting)).scalars().all()
        assert len(pids) == 1, pids
        assert (await conn.execute(text("SELECT pg_cancel_backend(:p)"), {"p": pids[0]})).scalar_one()


async def _audit_rows(engine: AsyncEngine, action: str) -> int:
    async with engine.connect() as conn:
        sql = "SELECT count(*) FROM audit_log WHERE action = :a"
        return int((await conn.execute(text(sql), {"a": action})).scalar_one())


@pytest.mark.parametrize(
    ("case", "action"),
    [("preferences", "user.show_masked_phone_changed"), ("admin-create", "drop.created")],
    ids=["user", "admin"],
)
async def test_a_repeat_after_the_first_failed_is_decided_afresh(
    api: ApiRig, contract: dict[str, Any], case: str, action: str
) -> None:
    prep = await CASES[case](api)
    key = uuid.uuid4()
    async with api.engine.connect() as holder:
        await _hold(holder, AUDIT_HOLD)
        first = asyncio.create_task(prep.send(key))
        await _until_waiting(api.engine)
        _assert_key_busy(await prep.send(key), contract, prep.op)
        await _cancel_waiting(api.engine)  # the first fails while it holds its key: rolled back
        failed = await first
        await holder.rollback()
    assert failed.status_code in (500, 503), failed.text  # a cancelled statement: rolled back either way
    assert await _key_rows(api.engine, prep, key) == 0 and await _audit_rows(api.engine, action) == 0
    fresh = await prep.send(key)
    assert fresh.status_code == prep.status, fresh.text  # evaluated afresh, not refused
    assert _answer(await prep.send(key)) == _answer(fresh)
    assert await _key_rows(api.engine, prep, key) == 1 and await _audit_rows(api.engine, action) == 1


# ---------------------------------------------------------------- criterion 3: the live join's row
async def _drop_free(engine: AsyncEngine, drop: uuid.UUID) -> bool:
    """True if nobody holds the drop row: a `FOR UPDATE NOWAIT` is granted."""
    async with engine.connect() as probe:
        try:
            await probe.execute(text("SELECT 1 FROM drops WHERE id = :d FOR UPDATE NOWAIT"), {"d": drop})
        except DBAPIError:
            return False
        finally:
            await probe.rollback()
    return True


async def _registered(engine: AsyncEngine, drop: uuid.UUID, user_id: uuid.UUID) -> int:
    async with engine.connect() as conn:
        sql = "SELECT count(*) FROM registrations WHERE drop_id = :d AND user_id = :u"
        return int((await conn.execute(text(sql), {"d": drop, "u": user_id})).scalar_one())


async def _write(api: ApiRig, who: Bidder, kind: str, key: uuid.UUID) -> httpx.Response:
    if kind == "consent":  # already on the current version: recorded again, no audit row
        body = {"version": api.settings.consent_version, "isAdult": True}
        return await api.client.post("/v1/me/consent", json=body, headers=who.headers(key))
    prefs = {"showMaskedPhone": True}
    return await api.client.patch("/v1/me/preferences", json=prefs, headers=who.headers(key))


async def _join(api: ApiRig, who: Bidder, drop: uuid.UUID, key: uuid.UUID) -> httpx.Response:
    return await api.client.post(f"/v1/drops/{drop}/registrations", headers=who.headers(key))  # ticked


@pytest.mark.usefixtures("paid_flags_on")
@pytest.mark.parametrize("kind", ["consent", "preferences"])
async def test_a_same_key_write_first_keeps_the_join_off_the_drop(api: ApiRig, kind: str) -> None:
    """BACKLOG §4 B20b row: the write holds the key (waiting on the holder: preferences at the audit lock,
    consent, which writes no audit row on its current version, at its user row); the live join with that key
    waits for the key before the drop row, so the drop stays free and a bid goes through. Then the write
    completes and the join, its key used by another request, is 422 with nothing registered. The holder lets
    go within the server's 2 s `lock_timeout` of both waits: a join, two polls, a probe, a bid (B13a D2)."""
    drop = await live_drop(api.engine, entry_fee_santim=1000)
    joiner = await _one(api, prefix="Joiner", balance_santim=5000)
    (player,) = await make_bidders(api.engine, api.jwt_keys, api.settings, drop, 1, prefix="Player")
    key = uuid.uuid4()
    user_row = ("SELECT 1 FROM users WHERE id = :u FOR NO KEY UPDATE", {"u": joiner.user_id})  # as lock_user
    hold = AUDIT_HOLD if kind == "preferences" else user_row
    async with api.engine.connect() as holder:
        await _hold(holder, hold)
        write = asyncio.create_task(_write(api, joiner, kind, key))
        await _until_waiting(api.engine, 1)
        join = asyncio.create_task(_join(api, joiner, drop, key))
        await _until_waiting(api.engine, 2)  # the join waits for the key
        assert await _drop_free(api.engine, drop)  # ... not under the drop row
        bid = await post_bid(api.client, player, drop, 1)
        assert bid.status_code == 201, bid.text  # the drop's bids don't queue behind the join
        assert not join.done() and not write.done()
        await holder.rollback()
    assert (await write).status_code == (204 if kind == "consent" else 200)
    joined = await join
    assert (joined.status_code, joined.json()["code"]) == (422, "VALIDATION"), joined.text
    assert await _registered(api.engine, drop, joiner.user_id) == 0


@pytest.mark.usefixtures("paid_flags_on")
@pytest.mark.parametrize("kind", ["consent", "preferences"])
async def test_a_same_key_write_during_a_live_join_is_503_at_once(
    api: ApiRig, contract: dict[str, Any], kind: str
) -> None:
    """The join holds the key (its waiting `lock_key`, before the drop) and waits on the drop row (held as the
    engine would): a same-key write's `lock_key_nowait`, the same lock space, answers 503 at once. The join
    then registers; the write's retry with that key is 422 (the key is the join's)."""
    drop = await live_drop(api.engine, entry_fee_santim=1000)
    joiner = await _one(api, prefix="Joiner", balance_santim=5000)
    key = uuid.uuid4()
    async with api.engine.connect() as holder:
        await _hold(holder, _drop_row(drop))
        join = asyncio.create_task(_join(api, joiner, drop, key))
        await _until_waiting(api.engine, 1)
        busy = await _write(api, joiner, kind, key)
        assert not join.done()
        op = ("POST", "/me/consent") if kind == "consent" else ("PATCH", "/me/preferences")
        _assert_key_busy(busy, contract, op)
        await holder.rollback()
    assert (await join).status_code == 201
    assert await _registered(api.engine, drop, joiner.user_id) == 1
    again = await _write(api, joiner, kind, key)
    assert (again.status_code, again.json()["code"]) == (422, "VALIDATION"), again.text


# ---------------------------------------------------------------- B10 plan D5 under a held key
@pytest.mark.usefixtures("paid_flags_on")
async def test_a_non_winner_is_403_before_the_key_even_while_it_is_held(api: ApiRig) -> None:
    """Security-privacy review (optional): the claims routes' 403 for anyone but the winner comes from an
    unlocked read before the key, so a non-winner whose own key is held still gets 403, never the 503."""
    won = await awarded_drop(api, losers=1, prefix="Held")
    (loser,) = won.losers
    key = uuid.uuid4()
    async with api.engine.connect() as holder:
        await holder.execute(
            text("SELECT pg_advisory_xact_lock(:ns, hashtext(:k))"),
            {"ns": IDEMPOTENCY_LOCK_NS, "k": f"user:{loser.user_id}:{key}"},
        )
        for path, body in (("/claim", {"contactPhone": PHONE}), ("/callback", None)):
            resp = await api.client.post(won.url(path), json=body, headers=loser.headers(key))
            assert (resp.status_code, resp.json()["code"]) == (403, "FORBIDDEN"), resp.text
        await holder.rollback()


# ---------------------------------------------------------------- B21h part A: the sign-in and the sign-up
VERIFY = ("POST", "/auth/otp/verify")
SIGNUP = ("POST", "/auth/signup")
NEW_NUMBER = "+251912000931"  # no account: verify answers PROFILE_REQUIRED
REPLAYED = "SELECT count(*) FROM auth_sessions WHERE revoke_reason = 'REPLAYED'"


def _assert_busy(resp: httpx.Response, contract: dict[str, Any], op: tuple[str, str]) -> None:
    """The sign-in routes' own 503 (0.13.25): the shared handler's for their NOWAIT row lock."""
    assert resp.status_code == 503, resp.text
    assert resp.headers["retry-after"] == "1"
    body = resp.json()
    # the shared handler's body, nothing of the request echoed (plan §1: no detail of its own on these routes)
    assert set(body) == {"type", "title", "status", "code", "detail"}, body
    assert (body["code"], body["detail"]) == ("INTERNAL", "busy, retry shortly"), body
    check(contract, op[0], op[1], resp)


async def _count(engine: AsyncEngine, sql: str, params: dict[str, Any] | None = None) -> int:
    async with engine.connect() as conn:
        return int((await conn.execute(text(sql), params or {})).scalar_one())


async def _phone_account(engine: AsyncEngine) -> uuid.UUID:
    """An ACTIVE account holding `E164`: verify signs it in."""
    user_id = uuid7()
    async with tx(engine) as conn:
        await conn.execute(
            text("INSERT INTO users (id, msisdn, handle, kyc_level) VALUES (:id, :m, 'Keyed_21h', 0)"),
            {"id": user_id, "m": E164},
        )
    return user_id


async def _number(engine: AsyncEngine, phone_hash: bytes) -> Any:
    async with engine.connect() as conn:
        sql = (
            "SELECT code_used_at, wrong_tries, replay_key_hash, replay_body_hash FROM otp_numbers "
            "WHERE phone_hash = :p"
        )
        return (await conn.execute(text(sql), {"p": phone_hash})).one()


async def _refresh(api: ApiRig, session: dict[str, Any]) -> int:
    resp = await api.client.post("/v1/auth/refresh", json={"refreshToken": session["refreshToken"]})
    return resp.status_code


@pytest.mark.parametrize("result", ["SIGNED_IN", "PROFILE_REQUIRED"])
async def test_a_same_key_verify_while_the_first_runs_is_503_at_once(
    api: ApiRig, contract: dict[str, Any], result: str
) -> None:
    """The first verify holds the number's row and waits on the holder: the account's `users` row
    `FOR UPDATE` (the new session's foreign-key KEY SHARE waits on it), or for a new number `signup_tokens`
    (the new token's insert). Three checks of the number, under its 6 per network."""
    if result == "SIGNED_IN":
        phone, user_id = E164, await _phone_account(api.engine)
        hold: tuple[str, dict[str, Any]] = _user_row(user_id)
    else:
        phone, hold = NEW_NUMBER, ("LOCK TABLE signup_tokens IN SHARE MODE", {})
    assert (await api.otp_request(phone)).status_code == 202
    code, key = api.sms.last_code(phone), uuid.uuid4()
    hasher = AuthHasher(api.settings.auth_hash_secret)
    async with api.engine.connect() as holder:
        await _hold(holder, hold)
        first = asyncio.create_task(api.otp_verify(code, phone, key))
        await _until_waiting(api.engine)  # the first holds the number's row and waits on the holder
        repeat = await api.otp_verify(code, phone, key)
        assert not first.done()  # answered while the first still runs: it didn't wait for it
        _assert_busy(repeat, contract, VERIFY)
        # the committed row: unchanged (the first's writes are uncommitted here; the failed-first case
        # below checks the row once the first has rolled back, where a count by the repeat would show)
        number = await _number(api.engine, hasher.phone(phone))
        assert (number.code_used_at, number.wrong_tries, number.replay_key_hash) == (None, 0, None)
        await holder.rollback()
    done = await first
    assert (done.status_code, done.json()["result"]) == (200, result), done.text  # the first completed
    again = await api.otp_verify(code, phone, key)  # after the first committed: B16's replay
    assert (again.status_code, again.json()["result"]) == (200, result), again.text
    if result == "SIGNED_IN":
        minted, stored = again.json()["session"], done.json()["session"]
        assert minted["refreshToken"] != stored["refreshToken"]  # a fresh session, never the stored one
        assert await _refresh(api, stored) == 401 and await _count(api.engine, REPLAYED) == 1
        assert await _refresh(api, minted) == 200
    else:
        fresh, voided = again.json()["signupToken"], done.json()["signupToken"]
        assert fresh != voided  # a fresh sign-up token, never the stored one
        refused = await signup(api, signup_body(voided))
        assert (refused.status_code, refused.json()["code"]) == (400, "SIGNUP_TOKEN_INVALID")
    number = await _number(api.engine, hasher.phone(phone))  # the replay state: HMACs, with the code
    assert bytes(number.replay_key_hash) == hasher.verify_key(phone, str(key))
    assert bytes(number.replay_body_hash) == hasher.verify_body(phone, str(key), code)
    assert await _count(api.engine, "SELECT count(*) FROM idempotency_keys") == 0  # the key tables keep none


async def test_a_same_key_signup_while_the_first_runs_is_503_at_once(
    api: ApiRig, contract: dict[str, Any]
) -> None:
    """The first sign-up holds the token's row and waits at its audit rows (its last step: the global
    lock)."""
    token, key = await signup_token(api), uuid.uuid4()
    body = signup_body(token)
    async with api.engine.connect() as holder:
        await _hold(holder, AUDIT_HOLD)
        first = asyncio.create_task(signup(api, body, key))
        await _until_waiting(api.engine)  # the first holds the token's row and waits on the holder
        repeat = await signup(api, body, key)
        assert not first.done()  # answered while the first still runs: it didn't wait for it
        _assert_busy(repeat, contract, SIGNUP)
        assert await _count(api.engine, "SELECT count(*) FROM users") == 0  # nothing made by the repeat
        await holder.rollback()
    done = await first
    assert done.status_code == 201, done.text  # the first completed
    again = await signup(api, body, key)  # after the first committed: B16c's replay
    assert again.status_code == 201, again.text
    assert again.json()["refreshToken"] != done.json()["refreshToken"]  # fresh, never the stored one
    assert await _refresh(api, done.json()) == 401 and await _count(api.engine, REPLAYED) == 1
    assert await _count(api.engine, "SELECT count(*) FROM users") == 1
    hasher = AuthHasher(api.settings.auth_hash_secret)
    async with api.engine.connect() as conn:  # the replay state: HMACs, with the token
        kept = (
            await conn.execute(
                text("SELECT replay_key_hash, replay_body_hash FROM signup_tokens WHERE token_hash = :h"),
                {"h": hasher.signup_token(token)},
            )
        ).one()
    sent = request_hash("POST", "/auth/signup", {k: v for k, v in body.items() if k != "signupToken"})
    assert bytes(kept.replay_key_hash) == hasher.signup_key(token, str(key))
    assert bytes(kept.replay_body_hash) == hasher.signup_body(token, str(key), sent)
    assert await _count(api.engine, "SELECT count(*) FROM idempotency_keys") == 0  # the key tables keep none


@pytest.mark.parametrize("route", ["verify", "signup"])
async def test_an_auth_repeat_after_the_first_failed_is_decided_afresh(
    api: ApiRig, contract: dict[str, Any], route: str
) -> None:
    """The first is cancelled while held (rolled back): nothing of the repeat or the first stayed (the
    number's row unchanged: no wrong try counted; the token unused, no account, no audit row), the code or
    the token is still usable, and the same key is evaluated afresh (a sign-in, not a replay: nothing
    revoked)."""
    key = uuid.uuid4()
    hasher = AuthHasher(api.settings.auth_hash_secret)
    if route == "verify":
        user_id = await _phone_account(api.engine)
        assert (await api.otp_request()).status_code == 202
        code = api.sms.last_code(E164)

        async def send() -> httpx.Response:
            return await api.otp_verify(code, E164, key)

        hold, op, status = _user_row(user_id), VERIFY, 200
    else:
        token = await signup_token(api)
        body = signup_body(token)

        async def send() -> httpx.Response:
            return await signup(api, body, key)

        hold, op, status = AUDIT_HOLD, SIGNUP, 201
    async with api.engine.connect() as holder:
        await _hold(holder, hold)
        first = asyncio.create_task(send())
        await _until_waiting(api.engine)
        _assert_busy(await send(), contract, op)
        await _cancel_waiting(api.engine)  # the first fails while it holds its row: rolled back
        failed = await first
        await holder.rollback()
    assert failed.status_code in (500, 503), failed.text  # a cancelled statement: rolled back either way
    assert await _count(api.engine, "SELECT count(*) FROM auth_sessions") == 0
    if route == "verify":
        number = await _number(api.engine, hasher.phone(E164))
        assert (number.code_used_at, number.wrong_tries, number.replay_key_hash) == (None, 0, None)
    else:
        unused = "SELECT count(*) FROM signup_tokens WHERE token_hash = :h AND used_at IS NULL"
        assert await _count(api.engine, unused, {"h": hasher.signup_token(token)}) == 1
        assert await _count(api.engine, "SELECT count(*) FROM users") == 0
        assert await _count(api.engine, "SELECT count(*) FROM audit_log WHERE action = 'user.signed_up'") == 0
    fresh = await send()
    assert fresh.status_code == status, fresh.text  # evaluated afresh, the code or token still usable
    assert await _count(api.engine, "SELECT count(*) FROM auth_sessions") == 1
    assert await _count(api.engine, REPLAYED) == 0


# ---------------------------------------------------------------- BACKLOG B21h row 4: safer play off
@pytest.fixture
async def api_off(
    app_engine: AsyncEngine, clean_db: DbUrls, telebirr_keys: KeySet, redis_url: str
) -> AsyncIterator[ApiRig]:
    """Phase 1's state (B20c): safer play off, so the limits and the break answer 409 `FLAG_OFF`."""
    rig, lifespan = await start_api(app_engine, telebirr_keys, clean_db, redis_url, safer_play_enabled=False)
    try:
        yield rig
    finally:
        await stop_api(rig, lifespan)


# the off branch takes no row after the key, only its replay read: the holder stops that read. `drop_app` may
# only SELECT and INSERT there, so the holder is the tables' owner (`drop_migrator`, `migrator_engine`).
KEYS_TABLE_HOLD: tuple[str, dict[str, Any]] = ("LOCK TABLE idempotency_keys IN ACCESS EXCLUSIVE MODE", {})


@pytest.mark.parametrize("case", ["limits", "break"])
async def test_safer_play_off_a_repeat_while_the_first_runs_is_503_at_once(
    api_off: ApiRig, migrator_engine: AsyncEngine, contract: dict[str, Any], case: str
) -> None:
    prep = await CASES[case](api_off)
    key = uuid.uuid4()
    async with migrator_engine.connect() as holder:
        await _hold(holder, KEYS_TABLE_HOLD)
        first = asyncio.create_task(prep.send(key))
        await _until_waiting(api_off.engine)  # the first holds its key and waits at its replay read
        repeat = await prep.send(key)
        assert not first.done()  # answered while the first still runs
        _assert_key_busy(repeat, contract, prep.op)  # the key first, as when on: never the off branch's 409
        await holder.rollback()
    done = await first
    assert (done.status_code, done.json()["code"]) == (409, "FLAG_OFF"), done.text  # the first completed
    again = await prep.send(key)
    assert _answer(again) == _answer(done)  # nothing stored: evaluated afresh, the same 409
    assert await _key_rows(api_off.engine, prep, key) == 0
