"""B05 admin drops: create (guardrails, criterion 1), publish, list."""

from __future__ import annotations

import csv
import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from app.core.drop_codes import PATTERN
from app.core.hashchain import iso_ms
from app.core.schedule import PHASE_KINDS, default_kinds
from app.shared.db import snapshot, tx
from tests._api import ApiRig
from tests._drops import insert_drop
from tools.admin_token import DEV_ADMIN_ID

pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parents[2]
LADDER_CSV = ROOT / "contracts" / "golden" / "ladder_validation_cases.csv"


def _ladder_cases() -> list[dict[str, str]]:
    lines = [ln for ln in LADDER_CSV.read_text(encoding="utf-8").splitlines() if not ln.startswith("#")]
    return list(csv.DictReader(lines))


LADDER_CASES = _ladder_cases()


async def _counts(api: ApiRig) -> tuple[int, int, int]:
    async with snapshot(api.engine) as conn:
        drops = (await conn.execute(text("SELECT count(*) FROM drops"))).scalar_one()
        audits = (await conn.execute(text("SELECT count(*) FROM audit_log"))).scalar_one()
        keys = (await conn.execute(text("SELECT count(*) FROM admin_idempotency_keys"))).scalar_one()
    return int(drops), int(audits), int(keys)


async def _create(api: ApiRig, body: dict[str, Any], key: uuid.UUID | None = None, role: str = "OPS") -> Any:
    return await api.client.post("/v1/admin/drops", json=body, headers=api.admin_headers(role, key))


async def _command(
    api: ApiRig, drop_id: str, action: str = "publish", reason: str = "ready for users", **kw: Any
) -> Any:
    return await api.client.post(
        f"/v1/admin/drops/{drop_id}/{action}", json={"reason": reason}, headers=api.admin_headers(**kw)
    )


# ------------------------------------------------------------------ criterion 1
def test_every_ladder_case_is_parametrized() -> None:
    assert len(LADDER_CASES) == 13 and len({c["case"] for c in LADDER_CASES}) == 13


@pytest.mark.parametrize("case", LADDER_CASES, ids=[c["case"] for c in LADDER_CASES])
async def test_ladder_case_via_admin_api(api: ApiRig, case: dict[str, str]) -> None:
    ladder = [int(f) * 100 for f in case["ladder_etb"].split()]
    entry = int(case["entry_etb"]) * 100
    body = await api.drop_body(entry_fee_santim=entry, ladderSantim=ladder)
    before = await _counts(api)
    resp = await _create(api, body)
    if case["expected"] == "OK":
        assert resp.status_code == 201, resp.text
        assert resp.json()["status"] == "DRAFT"
        assert resp.json()["ladderSantim"] == ladder and resp.json()["entryFeeSantim"] == entry
        assert resp.json()["maxSpendSantim"] == entry + sum(ladder)
    else:
        assert resp.status_code == 422, resp.text
        assert resp.json()["code"] == "LADDER_INVALID"
        assert resp.json()["reason"] == case["expected"]
        assert await _counts(api) == before


async def test_fee_not_whole_etb(api: ApiRig) -> None:
    for ladder, entry in (([250, 300], 0), ([200, 300], 1050)):
        resp = await _create(api, await api.drop_body(entry_fee_santim=entry, ladderSantim=ladder))
        assert (resp.status_code, resp.json()["code"], resp.json()["reason"]) == (
            422,
            "LADDER_INVALID",
            "NOT_WHOLE_ETB",
        )


# ------------------------------------------------------------------ create
async def test_create_draft_201_and_audited(api: ApiRig) -> None:
    body = await api.drop_body(entry_fee_santim=1000)
    resp = await _create(api, body)
    assert resp.status_code == 201, resp.text
    drop = resp.json()
    assert (drop["status"], drop["registeredCount"], drop["bidCount"]) == ("DRAFT", 0, 0)
    assert drop["startAt"] == body["startAt"] and "isRegistered" not in drop
    assert drop["maxDurationS"] is None  # B26c (0.13.36): always null
    async with snapshot(api.engine) as conn:
        audit = (
            await conn.execute(
                text(
                    "SELECT actor_type, actor_id, action, entity, entity_id, data FROM audit_log ORDER BY id"
                )
            )
        ).all()
        stored = (
            await conn.execute(
                text("SELECT max_duration_s, min_registrations, phases FROM drops WHERE id = :d"),
                {"d": drop["id"]},
            )
        ).one()
    assert len(audit) == 1
    actor_type, actor_id, action, entity, entity_id, data = audit[0]
    assert (actor_type, actor_id, action) == ("ADMIN", DEV_ADMIN_ID, "drop.created")
    assert (entity, str(entity_id)) == ("drop", drop["id"])
    data = json.loads(data) if isinstance(data, str) else data
    assert data["entryFeeSantim"] == 1000 and data["productId"] == body["productId"]
    # B26c: the kinds as given, no maxDurationS or minRegistrations (admin create takes neither)
    assert data["phaseKinds"] == list(PHASE_KINDS) and data["phases"] == [
        [0, 300],
        [1200, 180],
        [2100, 60],
        [2700, 30],
        [3600, 10],
    ]
    assert "maxDurationS" not in data and "minRegistrations" not in data
    # B26c: the column default (unused since B26a), no minimum (B25a), the kinds stored with the phases
    max_s, min_reg, phases = stored
    assert (max_s, min_reg) == (10_800, 0)
    phases = json.loads(phases) if isinstance(phases, str) else phases
    assert [p["kind"] for p in phases] == list(PHASE_KINDS)
    assert (await api.client.get(f"/v1/drops/{drop['id']}")).status_code == 404  # not public until published


async def test_create_answers_the_code(api: ApiRig) -> None:
    """B19a criterion 4: the DRAFT has its code at once; publish keeps it; a replay answers the same one."""
    body, key = await api.drop_body(entry_fee_santim=0), uuid.uuid4()
    created = (await _create(api, body, key)).json()
    assert PATTERN.fullmatch(created["code"])
    assert (await _create(api, body, key)).json()["code"] == created["code"]
    await api.publish(created["id"])
    public = await api.client.get(f"/v1/drops/by-code/{created['code']}")
    assert (public.status_code, public.json()["id"], public.json()["code"]) == (
        200,
        created["id"],
        created["code"],
    )
    assert created["product"]["category"] == "PHONE" and "imageSmall" not in created["product"]


async def test_create_same_key_replays(api: ApiRig) -> None:
    body = await api.drop_body()
    key = uuid.uuid4()
    first, second = await _create(api, body, key), await _create(api, body, key)
    assert first.status_code == second.status_code == 201 and first.json() == second.json()
    assert (await _counts(api))[0] == 1
    other = await _create(api, {**body, "entryFeeSantim": 1100}, key)  # another body, the same key
    assert (other.status_code, other.json()["code"]) == (422, "VALIDATION")
    assert "already used" in other.json()["detail"]  # the key's reuse, not a field (B26c: a valid body)


async def test_create_keys_are_per_admin(api: ApiRig) -> None:
    body, key = await api.drop_body(), uuid.uuid4()
    a = await api.client.post("/v1/admin/drops", json=body, headers=api.admin_headers("OPS", key))
    b = await api.client.post(
        "/v1/admin/drops", json=body, headers=api.admin_headers("OPS", key, sub=uuid.uuid4())
    )
    assert a.status_code == b.status_code == 201 and a.json()["id"] != b.json()["id"]


def _ph(*phases: tuple[int, int, str]) -> list[dict[str, Any]]:
    return [{"fromS": f, "resetS": r, "kind": k} for f, r, k in phases]


SIX = _ph(*((i * 60, 300 - i * 10, "FINAL") for i in range(6)))
PHASE_RULES: list[tuple[str, dict[str, Any], list[str | int], str]] = [
    ("reset_too_short", {"phases": _ph((0, 9, "FINAL"))}, ["body", "phases", 0, "resetS"],
     "reset_too_short"),  # B26c: renamed (reset_below_30s before)
    ("reset_too_long", {"phases": _ph((0, 3601, "FINAL"))}, ["body", "phases", 0, "resetS"],
     "reset_too_long"),  # B26c: an hour at most
    ("first_not_at_0", {"phases": _ph((10, 300, "FINAL"))}, ["body", "phases", 0, "fromS"],
     "first_phase_not_at_0"),
    ("reset_increases", {"phases": _ph((0, 60, "WARMUP"), (600, 300, "FINAL"))},
     ["body", "phases", 1, "resetS"], "reset_increases"),
    ("not_increasing", {"phases": _ph((0, 300, "WARMUP"), (0, 60, "FINAL"))},
     ["body", "phases", 1, "fromS"], "phases_not_increasing"),
    ("phase_too_late", {"phases": _ph((0, 300, "WARMUP"), (10_801, 60, "FINAL"))},
     ["body", "phases", 1, "fromS"], "phase_too_late"),  # B26c: within three hours
    ("no_phases", {"phases": []}, ["body", "phases"], "phases_length"),
    ("six_phases", {"phases": SIX}, ["body", "phases"], "phases_length"),  # B26c: 1–5
    ("kinds_not_in_order", {"phases": _ph((0, 300, "HOT"), (600, 180, "HEATING"), (1200, 60, "FINAL"))},
     ["body", "phases", 1, "kind"], "kinds_not_in_order"),
    ("last_kind_not_final", {"phases": _ph((0, 300, "WARMUP"), (600, 60, "HOT"))},
     ["body", "phases", 1, "kind"], "last_kind_not_final"),
]  # fmt: skip


@pytest.mark.parametrize(("name", "override", "loc", "kind"), PHASE_RULES, ids=[r[0] for r in PHASE_RULES])
async def test_create_phase_rules_422(
    api: ApiRig, name: str, override: dict[str, Any], loc: list[str | int], kind: str
) -> None:
    before = await _counts(api)
    resp = await _create(api, await api.drop_body(**override))
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), resp.text
    assert resp.json()["errors"] == [
        {"loc": loc, "msg": resp.json()["errors"][0]["msg"], "type": f"guardrail.{kind}"}
    ]
    assert await _counts(api) == before


async def test_create_reset_minimum_is_10_s(api: ApiRig) -> None:
    """B26a (ADR-020): Last call's 0:10 is the shortest reset admin create takes; 9 s is refused with the
    message saying so."""
    nine = await _create(api, await api.drop_body(phases=_ph((0, 9, "LAST"))))
    assert nine.status_code == 422 and nine.json()["errors"][0]["msg"] == "a reset must be at least 10 s"
    phases = _ph((0, 300, "WARMUP"), (2700, 30, "FINAL"), (3600, 10, "LAST"))
    ten = await _create(api, await api.drop_body(phases=phases))
    assert ten.status_code == 201, ten.text
    assert ten.json()["phases"] == phases  # B26c: served with the kinds given


async def test_create_stores_and_serves_the_kinds(api: ApiRig) -> None:
    """B26c: the kinds an admin gives are stored with the phases and served as given, at create and once
    published: three phases WARMUP, HOT, LAST (B26b's count rule would say WARMUP, HEATING, FINAL)."""
    phases = _ph((0, 300, "WARMUP"), (1200, 60, "HOT"), (3600, 10, "LAST"))
    assert default_kinds(3) != ("WARMUP", "HOT", "LAST")
    created = await api.create_drop(await api.drop_body(phases=phases))
    assert created["phases"] == phases
    async with snapshot(api.engine) as conn:
        stored = (
            await conn.execute(text("SELECT phases FROM drops WHERE id = :d"), {"d": created["id"]})
        ).scalar_one()
    stored = json.loads(stored) if isinstance(stored, str) else stored
    assert stored == [{"from_s": p["fromS"], "reset_s": p["resetS"], "kind": p["kind"]} for p in phases]
    await api.publish(created["id"])
    public = await api.client.get(f"/v1/drops/{created['id']}")
    assert public.json()["phases"] == phases and public.json()["maxDurationS"] is None


async def test_create_schedule_rules_422(api: ApiRig) -> None:
    past = await _create(api, await api.drop_body(start_in=-timedelta(minutes=1)))
    assert past.status_code == 422 and past.json()["errors"][0]["loc"] == ["body", "startAt"]
    body = await api.drop_body()
    same = await _create(api, {**body, "registrationOpensAt": body["startAt"]})
    assert same.status_code == 422 and same.json()["errors"][0]["loc"] == ["body", "registrationOpensAt"]


async def test_create_start_lead_is_15_minutes(api: ApiRig) -> None:
    """B25a plan D2: no funding gate, so the start needs 15 minutes' notice, not 30 (a start 20 minutes away
    was refused before); 14 minutes is still too soon."""
    twenty = await _create(api, await api.drop_body(start_in=timedelta(minutes=20)))
    assert twenty.status_code == 201, twenty.text
    soon = await _create(api, await api.drop_body(start_in=timedelta(minutes=14)))
    assert soon.status_code == 422, soon.text
    (error,) = soon.json()["errors"]
    assert (error["loc"], error["type"]) == (["body", "startAt"], "guardrail.start_too_soon")
    assert "15 minutes" in soon.json()["detail"]


async def test_create_registration_opens_just_before_start(api: ApiRig) -> None:
    """B25a: no T−30 rule for registration (`guardrail.registration_after_funding_gate` is gone): opening
    1 ms before the start passes; a join stays open while the drop is LIVE anyway (ADR-019)."""
    body = await api.drop_body()
    start = datetime.fromisoformat(body["startAt"])
    late = await _create(api, {**body, "registrationOpensAt": iso_ms(start - timedelta(milliseconds=1))})
    assert late.status_code == 201, late.text


async def test_create_unknown_product_or_no_image_422(api: ApiRig) -> None:
    unknown = await _create(api, await api.drop_body(uuid.uuid4()))
    assert unknown.status_code == 422 and unknown.json()["errors"][0]["type"] == "guardrail.product_unknown"
    imageless = await _create(api, await api.drop_body(await api.product(images=[])))
    assert (
        imageless.status_code == 422 and imageless.json()["errors"][0]["type"] == "guardrail.product_no_image"
    )


@pytest.mark.parametrize(
    "override",
    [
        {"entryFeeSantim": "1000"},
        {"entryFeeSantim": 1000.0},
        {"ladderSantim": [200, None]},
        {"minRegistrations": 0},
        {"minRegistrations": 2},  # B25c (folded into B26c): refused
        {"maxDurationS": 10_800},  # B26c: refused
        {"phases": [{"fromS": 0, "resetS": 300}]},  # B26c: a phase without its kind
        {"phases": [{"fromS": 0, "resetS": 300, "kind": "BOOST"}]},
        {"startAt": "2030-01-01T10:00:00"},  # no time zone
        {"startAt": 1_900_000_000},
        {"productId": "not-a-uuid"},
        {"phases": [{"fromS": 0, "resetS": 300, "extra": 1}]},
        {"phases": [{"from_s": 0, "reset_s": 300}]},
        {"surprise": True},
        {"maxDurationS": None},
    ],
)
async def test_create_body_is_exact(api: ApiRig, override: dict[str, Any]) -> None:
    resp = await _create(api, {**await api.drop_body(), **override})
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")


async def test_create_needs_idempotency_key(api: ApiRig) -> None:
    headers = api.admin_headers("OPS")
    del headers["Idempotency-Key"]
    resp = await api.client.post("/v1/admin/drops", json=await api.drop_body(), headers=headers)
    assert resp.status_code == 422


# ------------------------------------------------------------------ publish
async def test_publish_schedules_audits_and_enqueues(api: ApiRig) -> None:
    drop = await api.create_drop()
    resp = await _command(api, drop["id"])
    assert resp.status_code == 200, resp.text
    row = resp.json()
    assert row["id"] == drop["id"] and row["status"] == "SCHEDULED"
    assert (
        row["registeredCount"] == 0
        and row["feesCollectedSantim"] == 0
        and row["productCostSantim"] == 3_300_000
    )
    assert row["fundingRatio"] == 0.0
    listed = (await api.client.get("/v1/drops", params={"status": "upcoming"})).json()["items"]
    assert [d["id"] for d in listed] == [drop["id"]]
    async with snapshot(api.engine) as conn:
        audit = (await conn.execute(text("SELECT action, data FROM audit_log ORDER BY id"))).all()
        events = (await conn.execute(text("SELECT topic, payload FROM outbox ORDER BY id"))).all()
    assert [a for a, _ in audit] == ["drop.created", "drop.published"]
    published = audit[1][1] if isinstance(audit[1][1], dict) else json.loads(audit[1][1])
    assert published["reason"] == "ready for users"
    topic, payload = events[0]
    payload = payload if isinstance(payload, dict) else json.loads(payload)
    assert (topic, payload) == (
        "drops",
        {"type": "drop.published", "dropId": drop["id"], "startAt": drop["startAt"]},
    )


async def test_publish_twice_409_invalid_state_same_key_replays(api: ApiRig) -> None:
    drop = await api.create_drop()
    key = uuid.uuid4()
    first = await api.client.post(
        f"/v1/admin/drops/{drop['id']}/publish",
        json={"reason": "go live"},
        headers=api.admin_headers("OPS", key),
    )
    replayed = await api.client.post(
        f"/v1/admin/drops/{drop['id']}/publish",
        json={"reason": "go live"},
        headers=api.admin_headers("OPS", key),
    )
    assert first.status_code == replayed.status_code == 200 and first.json() == replayed.json()
    again = await _command(api, drop["id"])
    assert (again.status_code, again.json()["code"]) == (409, "INVALID_STATE")
    async with snapshot(api.engine) as conn:
        published = (
            await conn.execute(text("SELECT count(*) FROM audit_log WHERE action = 'drop.published'"))
        ).scalar_one()
    assert published == 1


async def test_publish_after_start_409(api: ApiRig) -> None:
    drop = await api.create_drop()
    async with tx(api.engine) as conn:
        await conn.execute(
            text(
                "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                "- interval '1 second', "
                "registration_opens_at = date_trunc('milliseconds', clock_timestamp()) - interval '1 day' "
                "WHERE id = :id"
            ),
            {"id": drop["id"]},
        )
    resp = await _command(api, drop["id"])
    assert (resp.status_code, resp.json()["code"]) == (409, "INVALID_STATE")
    assert "start time" in resp.json()["detail"]


async def test_publish_lead_is_15_minutes(api: ApiRig) -> None:
    """B25a plan D2: publish needs the start 15 minutes away (409 `INVALID_STATE` else), not the funding
    gate's 30: a draft whose start came to 20 minutes away publishes, one at 10 minutes doesn't."""
    for minutes, expected in ((20, 200), (10, 409)):
        drop = await api.create_drop()
        async with tx(api.engine) as conn:
            await conn.execute(
                text(
                    "UPDATE drops SET start_at = date_trunc('milliseconds', clock_timestamp()) "
                    "+ CAST(:m AS integer) * interval '1 minute' WHERE id = :id"
                ),
                {"id": drop["id"], "m": minutes},
            )
        resp = await _command(api, drop["id"])
        assert resp.status_code == expected, resp.text
        if expected == 409:
            assert resp.json()["code"] == "INVALID_STATE" and "15 minutes" in resp.json()["detail"]


async def _draft(
    api: ApiRig, phases: tuple[tuple[int, int], ...], kinds: tuple[str | None, ...] | None
) -> uuid.UUID:
    """A DRAFT as admin create made it before B26c (no kinds, up to 8 phases), or with a stored set only SQL
    can make: the database takes it, publish decides."""
    product = await api.product()
    async with tx(api.engine) as conn:
        drop_id, _ = await insert_drop(conn, product, status="DRAFT", phases=phases, kinds=kinds)
    return drop_id


THREE = ((0, 300), (1200, 60), (3600, 10))


async def test_publish_a_draft_without_kinds(api: ApiRig) -> None:
    """B26c plan D1: a DRAFT of 1–5 phases made before B26c publishes, named by its number of phases (as it
    is served already); nothing is written to its phases."""
    drop_id = await _draft(api, THREE, None)
    resp = await _command(api, str(drop_id))
    assert resp.status_code == 200, resp.text
    public = (await api.client.get(f"/v1/drops/{drop_id}")).json()
    assert [p["kind"] for p in public["phases"]] == ["WARMUP", "HEATING", "FINAL"]  # default_kinds(3)
    async with snapshot(api.engine) as conn:
        stored = (
            await conn.execute(text("SELECT phases FROM drops WHERE id = :d"), {"d": drop_id})
        ).scalar_one()
    stored = json.loads(stored) if isinstance(stored, str) else stored
    assert all("kind" not in p for p in stored)


@pytest.mark.parametrize(
    ("phases", "loc", "kind", "msg"),
    [
        (
            tuple((i * 60, 300 - i * 10) for i in range(6)),
            ["drop", "phases"],
            "phases_length",
            "give 1 to 5 phases",
        ),
        # concurrency-clock MINOR 2: a first reset of 2 h, taken before B26c (the safety stop allowed 3 h)
        (
            ((0, 7200), (1200, 60)),
            ["drop", "phases", 0, "resetS"],
            "reset_too_long",
            "a reset can be at most 3600 s (an hour)",
        ),
    ],
    ids=["six_phases", "reset_over_an_hour"],
)
async def test_publish_refuses_an_old_draft_past_todays_rules(
    api: ApiRig, phases: tuple[tuple[int, int], ...], loc: list[str | int], kind: str, msg: str
) -> None:
    """B26c plan D1: a DRAFT made before B26c that today's phase rules refuse (6–8 phases: no valid naming; a
    reset over an hour) answers the rule at publish (create it again), and it stays a DRAFT."""
    drop_id = await _draft(api, phases, None)
    resp = await _command(api, str(drop_id))
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), resp.text
    error = resp.json()["errors"][0]
    assert (error["loc"], error["type"], error["msg"]) == (loc, f"guardrail.{kind}", msg)
    async with snapshot(api.engine) as conn:
        status = (
            await conn.execute(text("SELECT status FROM drops WHERE id = :d"), {"d": drop_id})
        ).scalar_one()
    assert status == "DRAFT"


@pytest.mark.parametrize(
    ("kinds", "index", "kind"),
    [
        (("WARMUP", None, "LAST"), 1, "kind_unknown"),  # a partial set
        (("HOT", "WARMUP", "LAST"), 1, "kinds_not_in_order"),
        (("WARMUP", "HEATING", "HOT"), 2, "last_kind_not_final"),
    ],
)
async def test_publish_checks_stored_kinds(
    api: ApiRig, kinds: tuple[str | None, ...], index: int, kind: str
) -> None:
    """B26c plan D1: publish checks a stored set of kinds again (only SQL can store a bad one), pointing at
    the phase's kind."""
    drop_id = await _draft(api, THREE, kinds)
    resp = await _command(api, str(drop_id))
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION"), resp.text
    error = resp.json()["errors"][0]
    assert (error["loc"], error["type"]) == (["drop", "phases", index, "kind"], f"guardrail.{kind}")


async def test_publish_product_lost_its_image_409(api: ApiRig) -> None:
    drop = await api.create_drop()
    async with tx(api.engine) as conn:
        await conn.execute(
            text("UPDATE products SET images = '{}' WHERE id = :p"), {"p": drop["product"]["id"]}
        )
    resp = await _command(api, drop["id"])
    assert (resp.status_code, resp.json()["code"]) == (409, "INVALID_STATE")


@pytest.mark.parametrize(
    "reason",
    [
        "call +251 911 234 567 first",
        "call 0911  234567 first",  # two spaces: past the log redaction regex (security review L3)
        "number 0911/234/567",
        "ping 0911_234_567",
        "call ٠٩١١٢٣٤٥٦٧ now",  # Arabic-Indic digits
        "ask abebe@example.et",
        "ok",
        "x" * 501,
    ],
)
async def test_publish_bad_reason_422(api: ApiRig, reason: str) -> None:
    drop = await api.create_drop()
    resp = await _command(api, drop["id"], reason=reason)
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")
    assert reason not in resp.text  # inputs are never echoed


async def test_publish_ordinary_reason_with_a_date_is_fine(api: ApiRig) -> None:
    drop = await api.create_drop()
    assert (await _command(api, drop["id"], reason="moved from 1 Dec, 2 bids rule ok")).status_code == 200


@pytest.mark.parametrize(
    "start", ["9999-12-31T23:59:59-23:59", "1999-12-31T23:59:59Z", "2100-01-01T00:00:00Z"]
)
async def test_create_far_times_422_not_500(api: ApiRig, start: str) -> None:
    """Security review L2: an offset time that overflows in UTC conversion is a 422, never a 500."""
    resp = await _create(api, {**await api.drop_body(), "startAt": start})
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")


async def test_unknown_command_422(api: ApiRig) -> None:
    """B07 implements pause / resume / cancel (`test_admin_lifecycle_api.py`); anything else is still 422."""
    drop = await api.create_drop()
    resp = await _command(api, drop["id"], action="explode")
    assert (resp.status_code, resp.json()["code"]) == (422, "VALIDATION")


@pytest.mark.parametrize("action", ["pause", "resume", "cancel"])
async def test_commands_on_a_draft_409(api: ApiRig, action: str) -> None:
    drop = await api.create_drop()
    resp = await _command(api, drop["id"], action=action)
    assert (resp.status_code, resp.json()["code"]) == (409, "INVALID_STATE")


async def test_publish_unknown_drop_404(api: ApiRig) -> None:
    resp = await _command(api, str(uuid.uuid4()))
    assert (resp.status_code, resp.json()["code"]) == (404, "NOT_FOUND")


# ------------------------------------------------------------------ list
@pytest.mark.usefixtures("paid_flags_on")
async def test_admin_list_rows(api: ApiRig) -> None:
    draft = await api.create_drop(await api.drop_body(start_in=timedelta(hours=5)))
    paid = await api.scheduled_drop(entry_fee_santim=1000, start_in=timedelta(hours=3))
    for i in range(3):
        s = await api.consented_session(f"25191100020{i}")
        await api.fund(s, 5000)
        joined = await api.client.post(f"/v1/drops/{paid}/registrations", headers=api.write_headers(s))
        assert joined.status_code == 201
    resp = await api.client.get("/v1/admin/drops", headers=api.admin_headers("FINANCE"))
    assert resp.status_code == 200, resp.text
    rows = resp.json()
    assert [r["id"] for r in rows] == [draft["id"], str(paid)]  # newest start first; DRAFT included
    r = rows[1]
    assert (r["status"], r["registeredCount"], r["bidCount"]) == ("SCHEDULED", 3, 0)
    assert all("minRegistrations" not in row for row in rows)  # B25c (folded into B26c): no longer sent
    assert r["feesCollectedSantim"] == 3000 and r["productCostSantim"] == 3_300_000
    assert r["fundingRatio"] == 0.0009  # 3000 / 3,300,000, 4 places, floored
    assert r["productName"] == "Galaxy A17" and rows[0]["status"] == "DRAFT"


async def test_admin_list_zero_cost_has_no_funding_ratio(api: ApiRig) -> None:
    await api.create_drop(await api.drop_body(await api.product(cost_santim=0)))
    rows = (await api.client.get("/v1/admin/drops", headers=api.admin_headers("ADMIN"))).json()
    assert "fundingRatio" not in rows[0]
