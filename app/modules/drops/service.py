"""Drops: public reads, admin create/publish with guardrails, the join lock, share text (B05).

All functions run inside the caller's transaction and never commit.

- **Public reads** hide DRAFT drops. Buckets (contract `GET /drops`): live = LIVE, PAUSED; upcoming =
  SCHEDULED; results = the finished statuses (with the old POSTPONED: none is produced since B25a). Keyset
  pages of `PAGE_SIZE`, ordered by `start_at` (ascending for live/upcoming, descending for results), ties by
  id. The cursor is opaque base64url JSON.
- **Create** (`create_draft`): ladder guardrails (`core.fees.validate_ladder_santim` → 422 `LADDER_INVALID`
  with `reason`), then phases (`core.schedule.validate_phases`), their kinds (`validate_phase_kinds`; B26c),
  the product (exists, has an image) and the schedule on the DB clock with the caller's start lead (B25e: the
  server's `MIN_START_LEAD_S`, 15 minutes in production) (→ 422 `VALIDATION` with `errors[].loc`). Times are
  floored to the millisecond. The kinds are stored with the phases; B26c: no `max_duration_s` (the column's
  unused default) and `min_registrations` 0 (decides nothing since B25a).
- **Publish**: `FOR UPDATE` on the drop, then DRAFT → SCHEDULED only while `start_at` is at least the start
  lead away (B25a: 15 minutes; B25e: the caller's) and the product has an image (else 409 `INVALID_STATE`);
  the guardrails run again, the stored kinds included (`validate_stored_kinds`: a DRAFT made before B26c has
  none and is named by count). Enqueues `drop.published` on the `drops` topic (workers only, B10 new-drop
  alerts).
- **Join lock**: `lock_for_registration` = `FOR SHARE` (TDD §5.5).
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.clock import Phase, from_ms, to_ms
from app.core.drop_codes import parse as parse_code
from app.core.fees import max_spend, validate_ladder_santim
from app.core.hashchain import iso_ms
from app.core.limits import ADDIS_ABABA
from app.core.money import Santim, format_etb
from app.core.schedule import (
    PhaseKind,
    join_open,
    phase_kinds,
    validate_phase_kinds,
    validate_phases,
    validate_postpone,
    validate_schedule,
    validate_stored_kinds,
)
from app.modules.drops import repo
from app.modules.drops.products import (
    KitItem,
    ProductContent,
    ProductKind,
    content_of,
    kit_items,
    ordered_specs,
)
from app.shared.errors import ErrorCode, ProblemError
from app.shared.ids import uuid7
from app.shared.outbox import DROPS_TOPIC, enqueue
from app.shared.redaction import public_text_problem

Bucket = Literal["live", "upcoming", "results"]
KindFilter = Literal["product", "kit"]  # B33: `GET /drops` `kind`
_KINDS: Final[dict[str, ProductKind]] = {"product": "PRODUCT", "kit": "KIT"}
BUCKETS: Final[dict[str, tuple[tuple[str, ...], bool]]] = {  # statuses, descending
    "live": (("LIVE", "PAUSED"), False),
    "upcoming": (("SCHEDULED",), False),
    # B07: POSTPONED is final, so it is listed with the other final statuses (in `upcoming` it would sort
    # first, its start passed, and stay there for good). B25a: no longer produced; old drops keep it
    "results": (("CLOSED", "AWARDED", "NO_WINNER", "FULFILLED", "FORFEITED", "CANCELLED", "POSTPONED"), True),
}
WINNER_STATUSES: Final = frozenset({"AWARDED", "FULFILLED", "FORFEITED"})
PAGE_SIZE: Final = 20
CURSOR_MAX_LEN: Final = 200
_CURSOR_MS_MAX: Final = 4_102_444_800_000  # 2100-01-01: a start time in a cursor is never later


@dataclass(frozen=True, slots=True)
class ProductView:
    id: uuid.UUID
    name: str
    images: tuple[str, ...]
    specs: Mapping[str, str]
    condition: str
    warranty: str | None
    reference_price_santim: Santim | None
    reference_source: str | None
    retailer_reference: str | None
    delivery_terms: str | None
    cost_santim: Santim
    category: str  # B19a, B33: `products.CATEGORIES` (0025's CHECK)
    image_small: str | None  # B19a: request 012's sizes (https, admin-given)
    image_medium: str | None
    kind: ProductKind  # B33 (0025): a KIT has 2–12 `items`, a PRODUCT none
    items: tuple[KitItem, ...]
    # B36 (0028): read only with one drop (`repo._ONE_COLS`); None from a list, which never sends it
    content: ProductContent | None = None


@dataclass(frozen=True, slots=True)
class DropView:
    id: uuid.UUID
    code: str  # B19a: DR- + 5 Crockford, given by the database (0015)
    status: str
    registration_opens_at: datetime
    start_at: datetime
    ladder: tuple[Santim, ...]
    phases: tuple[Phase, ...]
    # B26b: one kind per phase (`core.schedule.phase_kinds`), None past five phases; never hashed
    phase_kinds: tuple[PhaseKind, ...] | None
    # B26c: each phase's `kind` as stored (None where it has none: a drop made before B26c), for publish
    stored_kinds: tuple[object, ...]
    entry_fee_santim: Santim
    started_at: datetime | None
    deadline_at: datetime | None
    last_seq: int
    leader_user_id: uuid.UUID | None
    closed_at: datetime | None
    product: ProductView
    postponed_from_start_at: datetime | None = None  # B25 (0023): the first start, once an admin moved it

    @property
    def max_spend_santim(self) -> Santim:
        return max_spend(self.entry_fee_santim, self.ladder)

    @property
    def winner_user_id(self) -> uuid.UUID | None:
        """The winner once the drop is awarded (the last bidder; `awards` rows arrive with B07)."""
        return self.leader_user_id if self.status in WINNER_STATUSES else None

    def join_open(self, now: datetime) -> bool:
        """`DropSummary.joinOpen` (B20a) at `now`, the DB clock: the join's own rule
        (`core.schedule.join_open`), which the join decides again under the drop lock."""
        deadline = None if self.deadline_at is None else to_ms(self.deadline_at)
        return join_open(self.status, to_ms(self.registration_opens_at), deadline, to_ms(now))


@dataclass(frozen=True, slots=True)
class DropForJoin:
    """The drop row as the join/leave transaction sees it under its lock (`FOR SHARE`, or `FOR UPDATE` from
    the start time on: B20a)."""

    id: uuid.UUID
    status: str
    registration_opens_at: datetime
    start_at: datetime
    entry_fee_santim: Santim
    last_seq: int
    started_at: datetime | None
    deadline_at: datetime | None
    floor_at: datetime | None  # B21f: the drop's time floor, read with the lock; None before the start


@dataclass(frozen=True, slots=True)
class DropForBid:
    """The drop row as the bid transaction sees it under `FOR UPDATE` (B06). Times are ms-aligned (0001
    CHECKs), so `core.clock.to_ms` is exact."""

    id: uuid.UUID
    status: str
    start_at: datetime
    ladder: tuple[Santim, ...]
    phases: tuple[Phase, ...]
    max_duration_s: int
    started_at: datetime | None
    deadline_at: datetime | None
    paused_total_ms: int
    last_seq: int
    leader_user_id: uuid.UUID | None
    last_bid_hash: bytes | None
    genesis_hash: bytes | None
    floor_at: datetime | None  # B21f: the drop's time floor, read with the lock; None before the start


@dataclass(frozen=True, slots=True)
class DraftSpec:
    product_id: uuid.UUID
    registration_opens_at: datetime
    start_at: datetime
    ladder_santim: tuple[int, ...]
    entry_fee_santim: int
    phases: tuple[Phase, ...]
    kinds: tuple[PhaseKind, ...]  # B26c: one per phase, checked by `core.schedule.validate_phase_kinds`


def _json(value: object) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _view(row: Any) -> DropView:
    phases = _json(row.phases)  # parsed once: the clock's phases and the kinds read the same list
    one = row._mapping  # B36: the detail's reads carry the content and the key order (`repo._ONE_COLS`)
    has_content = "p_description" in one
    product = ProductView(
        id=row.product_id,
        name=row.p_name,
        images=tuple(row.p_images),
        specs=ordered_specs(row.p_specs, one["p_spec_order"] if has_content else None),
        condition=row.p_condition,
        warranty=row.p_warranty,
        reference_price_santim=None if row.p_reference_price is None else Santim(int(row.p_reference_price)),
        reference_source=row.p_reference_source,
        retailer_reference=row.p_retailer_reference,
        delivery_terms=row.p_delivery_terms,
        cost_santim=Santim(int(row.p_cost)),
        category=row.p_category,
        image_small=row.p_image_small,
        image_medium=row.p_image_medium,
        kind=row.p_kind,
        items=kit_items(row.p_items),
        content=content_of(
            one["p_description"],
            one["p_key_facts"],
            one["p_highlights"],
            one["p_business_ideas"],
            one["p_images_small"],
        )
        if has_content
        else None,
    )
    return DropView(
        id=row.id,
        code=row.code,
        status=row.status,
        registration_opens_at=row.registration_opens_at,
        start_at=row.start_at,
        ladder=tuple(Santim(int(f)) for f in row.fee_ladder_santim),
        phases=_phases(phases),
        phase_kinds=_kinds(phases),
        stored_kinds=tuple(p.get("kind") for p in phases),
        entry_fee_santim=Santim(int(row.entry_fee_santim)),
        started_at=row.started_at,
        deadline_at=row.deadline_at,
        last_seq=int(row.last_seq),
        leader_user_id=row.leader_user_id,
        closed_at=row.closed_at,
        product=product,
        postponed_from_start_at=row.postponed_from_start_at,
    )


def _validation(detail: str, *errors: tuple[Sequence[str | int], str, str]) -> ProblemError:
    return ProblemError(
        ErrorCode.VALIDATION,
        422,
        detail,
        errors=[
            {"loc": list(loc), "msg": msg, "type": f"guardrail.{kind.lower()}"} for loc, msg, kind in errors
        ],
    )


# ------------------------------------------------------------------ public reads
def encode_cursor(bucket: str, view: DropView, kind: KindFilter | None = None) -> str:
    """The next page's cursor: the bucket, the last drop's start and id, and (B33) the `kind` filter when one
    was given. A page without `kind` writes no `k`, as every cursor before B33 did, so those keep paging."""
    data: dict[str, Any] = {"b": bucket, "s": to_ms(view.start_at), "i": str(view.id)}
    if kind is not None:
        data["k"] = kind
    raw = json.dumps(data, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).rstrip(b"=").decode("ascii")


def decode_cursor(bucket: str, cursor: str, kind: KindFilter | None = None) -> tuple[datetime, uuid.UUID]:
    """422 `VALIDATION` for a malformed cursor, or one from another bucket or (B33) another `kind`: its `k`
    must be this request's `kind`, absent when there is none."""
    bad = _validation(
        "cursor is malformed or from another status or kind", (("query", "cursor"), "bad cursor", "cursor")
    )
    if len(cursor) > CURSOR_MAX_LEN:
        raise bad
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if not isinstance(data, dict) or data.get("b") != bucket or type(data.get("s")) is not int:
            raise ValueError("cursor fields")
        if data.get("k") != kind:
            raise ValueError("cursor from another kind")
        if not 0 <= data["s"] <= _CURSOR_MS_MAX:  # security review L2: no OverflowError → 500
            raise ValueError("cursor time out of range")
        return from_ms(data["s"]), uuid.UUID(str(data["i"]))
    except (ValueError, TypeError, KeyError, OverflowError, binascii.Error, UnicodeDecodeError):
        raise bad from None


async def list_public(
    conn: AsyncConnection, bucket: Bucket, cursor: str | None, kind: KindFilter | None = None
) -> tuple[list[DropView], str | None]:
    """A page of `bucket`; with `kind` (B33) only drops whose product is of that kind."""
    statuses, descending = BUCKETS[bucket]
    after = None if cursor is None else decode_cursor(bucket, cursor, kind)
    rows = await repo.list_public(
        conn,
        statuses,
        descending=descending,
        after=after,
        limit=PAGE_SIZE + 1,
        kind=None if kind is None else _KINDS[kind],
    )
    views = [_view(r) for r in rows[:PAGE_SIZE]]
    next_cursor = encode_cursor(bucket, views[-1], kind) if len(rows) > PAGE_SIZE else None
    return views, next_cursor


async def get_public(conn: AsyncConnection, drop_id: uuid.UUID, *, content: bool = False) -> DropView:
    """A published drop, or 404 `NOT_FOUND` (missing and DRAFT look the same to users). `content` (B36): with
    the prize content (`DropView.product.content`) and `specs` in the admin's order, for the drop detail."""
    row = await repo.get_public(conn, drop_id, content=content)
    if row is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such drop")
    return _view(row)


def public_code(raw: str) -> str:
    """B19a: the canonical code `raw` spells (any spelling `core.drop_codes.parse` reads), or 404 `NOT_FOUND`
    before any database work (never 422: the contract). Its 404 is the same as an unknown code's."""
    code = parse_code(raw)
    if code is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such drop")
    return code


async def get_public_by_code(conn: AsyncConnection, code: str, *, content: bool = False) -> DropView:
    """B19a: the published drop with this canonical code (`public_code`), or 404 `NOT_FOUND`: an unknown code
    and a DRAFT's look the same. `content` as in `get_public`."""
    row = await repo.get_public_by_code(conn, code, content=content)
    if row is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such drop")
    return _view(row)


@dataclass(frozen=True, slots=True)
class JoinWindow:
    """An unlocked look at a drop's registration window, with the DB clock (`now`)."""

    status: str
    registration_opens_at: datetime
    start_at: datetime
    deadline_at: datetime | None
    entry_fee_santim: Santim
    now: datetime


async def peek_registration(conn: AsyncConnection, drop_id: uuid.UUID) -> JoinWindow:
    """No lock: for cheap rejections before `lock_for_registration` (like TDD §5.2's pre-checks). A refusal
    from this read is right when it is made: with the row unchanged a LIVE window only closes as time passes,
    and only a bid or a resume, both under the drop's `FOR UPDATE`, can move a deadline
    (`core.schedule.join_open`). Only acceptance needs the lock. 404 for a missing or DRAFT drop."""
    row = await repo.peek(conn, drop_id)
    if row is None or row.status == "DRAFT":
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such drop")
    return JoinWindow(
        status=row.status,
        registration_opens_at=row.registration_opens_at,
        start_at=row.start_at,
        deadline_at=row.deadline_at,
        entry_fee_santim=Santim(int(row.entry_fee_santim)),
        now=row.now,
    )


async def lock_for_registration(
    conn: AsyncConnection, drop_id: uuid.UUID, *, exclusive: bool = False
) -> DropForJoin:
    """The drop's join lock (TDD §5.5), or 404 `NOT_FOUND` for a missing or DRAFT drop: `FOR SHARE`, or with
    `exclusive` (a join from the start time on, `core.schedule.join_exclusive`; B20a, D1) `FOR UPDATE`, which
    queues in turn with the bids, the close and the start. Read the DB clock **after** this returns."""
    row = await repo.lock_for_join(conn, drop_id, exclusive=exclusive)
    if row is None or row.status == "DRAFT":
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such drop")
    return DropForJoin(
        id=row.id,
        status=row.status,
        registration_opens_at=row.registration_opens_at,
        start_at=row.start_at,
        entry_fee_santim=Santim(int(row.entry_fee_santim)),
        last_seq=int(row.last_seq),
        started_at=row.started_at,
        deadline_at=row.deadline_at,
        floor_at=row.floor_at,
    )


async def lock_for_bid(conn: AsyncConnection, drop_id: uuid.UUID) -> DropForBid:
    """`FOR UPDATE` on the drop (TDD §5.2: the first lock of a bid), or 404 `NOT_FOUND` for a missing or DRAFT
    drop. Read the DB clock **after** this returns."""
    row = await repo.lock_for_bid(conn, drop_id)
    if row is None or row.status == "DRAFT":
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such drop")
    phases = tuple(Phase(int(p["from_s"]), int(p["reset_s"])) for p in _json(row.phases))
    return DropForBid(
        id=row.id,
        status=row.status,
        start_at=row.start_at,
        ladder=tuple(Santim(int(f)) for f in row.fee_ladder_santim),
        phases=phases,
        max_duration_s=int(row.max_duration_s),
        started_at=row.started_at,
        deadline_at=row.deadline_at,
        paused_total_ms=int(row.paused_total_ms),
        last_seq=int(row.last_seq),
        leader_user_id=row.leader_user_id,
        last_bid_hash=None if row.last_bid_hash is None else bytes(row.last_bid_hash),
        genesis_hash=None if row.genesis_hash is None else bytes(row.genesis_hash),
        floor_at=row.floor_at,
    )


async def record_bid(
    conn: AsyncConnection,
    drop: DropForBid,
    *,
    seq: int,
    leader: uuid.UUID,
    deadline: datetime,
    last_hash: bytes,
    genesis: bytes,
    at: datetime,
) -> None:
    """The drop's projection after an accepted bid, in the bid's transaction (TDD §5.2): `last_seq`, leader,
    deadline, chain head, `version + 1`; `genesis_hash` filled if the start didn't set it; B21f: the time
    floor at the bid's time `at`. A deadline or a floor that would move back is refused (plan D2): a caller
    bug."""
    if not await repo.record_bid(
        conn, drop.id, seq=seq, leader=leader, deadline=deadline, last_hash=last_hash, genesis=genesis, at=at
    ):
        raise RuntimeError("drop row changed under its own lock (caller bug)")


# ------------------------------------------------------------------ admin
def _check_ladder(ladder: Sequence[int], entry: int) -> None:
    try:
        code: str = validate_ladder_santim([Santim(f) for f in ladder], Santim(entry))
    except ValueError:  # not whole ETB (plan D3)
        code = "NOT_WHOLE_ETB"
    if code != "OK":
        raise ProblemError(ErrorCode.LADDER_INVALID, 422, "the fee ladder breaks a guardrail", reason=code)


_PHASE_FIELD: Final = {
    "RESET_TOO_SHORT": "resetS",
    "RESET_TOO_LONG": "resetS",
    "RESET_INCREASES": "resetS",
    "PHASES_NOT_INCREASING": "fromS",
    "FIRST_PHASE_NOT_AT_0": "fromS",
    "PHASE_TOO_LATE": "fromS",
}
_PHASE_MSG: Final = {  # the numbers are `core.schedule`'s MAX_PHASES, MIN_RESET_S, MAX_RESET_S, MAX_FROM_S
    "PHASES_LENGTH": "give 1 to 5 phases",
    "FIRST_PHASE_NOT_AT_0": "the first phase must start at 0 s",
    "RESET_TOO_SHORT": "a reset must be at least 10 s",
    "RESET_TOO_LONG": "a reset can be at most 3600 s (an hour)",
    "PHASES_NOT_INCREASING": "phase start times must increase",
    "RESET_INCREASES": "a later phase can't have a longer reset",
    "PHASE_TOO_LATE": "a phase must start within 10800 s (three hours)",
}
_KIND_MSG: Final = {
    "KINDS_LENGTH": "give one kind per phase, 1 to 5",  # PHASES_LENGTH answers first
    "KIND_UNKNOWN": "each phase needs a kind: WARMUP, HEATING, HOT, FINAL or LAST",
    "KINDS_NOT_IN_ORDER": "kinds go WARMUP, HEATING, HOT, FINAL, LAST, each at most once",
    "LAST_KIND_NOT_FINAL": "the last phase must be FINAL or LAST",
}


def _check_phases(phases: Sequence[Phase], where: str) -> None:
    code, index = validate_phases(phases)
    if code == "OK":
        return
    loc: list[str | int] = [where, "phases"]
    if index is not None:
        loc += [index, _PHASE_FIELD[code]]
    raise _validation("the phases break a guardrail", (loc, _PHASE_MSG[code], code))


def _raise_kinds(code: str, index: int | None, where: str) -> None:
    if code == "OK":
        return
    loc: list[str | int] = [where, "phases"]
    if index is not None:
        loc += [index, "kind"]
    raise _validation("the phase kinds break a guardrail", (loc, _KIND_MSG[code], code))


def _lead_words(lead_ms: int) -> str:
    """The start lead as the texts say it (B25e): "15 minutes", "1 minute", or seconds when it isn't whole
    minutes ("90 seconds")."""
    seconds, rest = divmod(lead_ms, 1000)
    if rest:
        return f"{lead_ms} ms"
    minutes, odd = divmod(seconds, 60)
    if odd or not minutes:
        return f"{seconds} second{'' if seconds == 1 else 's'}"
    return f"{minutes} minute{'' if minutes == 1 else 's'}"


def _check_schedule(opens: datetime, start: datetime, now: datetime, where: str, *, lead_ms: int) -> None:
    code = validate_schedule(to_ms(opens), to_ms(start), to_ms(now), lead_ms=lead_ms)
    if code == "START_NOT_IN_FUTURE":
        raise _validation(
            "the start time must be in the future", ((where, "startAt"), "not in the future", code)
        )
    if code == "START_TOO_SOON":  # B25a plan D2: players' notice (no funding gate); B25e: the server's lead
        lead = _lead_words(lead_ms)
        raise _validation(
            f"the start must be at least {lead} away (players get notice of it)",
            ((where, "startAt"), f"at least {lead} ahead", code),
        )
    if code == "REGISTRATION_NOT_BEFORE_START":
        raise _validation(
            "registration must open before the start",
            ((where, "registrationOpensAt"), "must be before startAt", code),
        )


async def _check_product(conn: AsyncConnection, product_id: uuid.UUID) -> None:
    images = await repo.product_images(conn, product_id)
    if images is None:
        raise _validation("unknown product", (("body", "productId"), "no such product", "PRODUCT_UNKNOWN"))
    if not images:
        raise _validation(
            "the product has no image", (("body", "productId"), "add an image first", "PRODUCT_NO_IMAGE")
        )


async def create_draft(conn: AsyncConnection, spec: DraftSpec, now: datetime, *, lead_ms: int) -> DropView:
    """Validate and insert a DRAFT drop. `now` is the DB clock (`db_now_ms`); `lead_ms` the server's start
    lead (B25e, `Settings.min_start_lead_ms`)."""
    _check_ladder(spec.ladder_santim, spec.entry_fee_santim)
    _check_phases(spec.phases, "body")
    _raise_kinds(*validate_phase_kinds(spec.kinds), "body")
    if len(spec.kinds) != len(spec.phases):  # one kind per phase (B26c concurrency-clock NIT 1)
        _raise_kinds("KINDS_LENGTH", None, "body")
    await _check_product(conn, spec.product_id)
    opens, start = from_ms(to_ms(spec.registration_opens_at)), from_ms(to_ms(spec.start_at))
    _check_schedule(opens, start, now, "body", lead_ms=lead_ms)
    drop_id = uuid7()
    await repo.insert_draft(
        conn,
        drop_id=drop_id,
        product_id=spec.product_id,
        registration_opens_at=opens,
        start_at=start,
        ladder=list(spec.ladder_santim),
        phases=[(p.from_s, p.reset_s, k) for p, k in zip(spec.phases, spec.kinds, strict=True)],
        entry_fee_santim=spec.entry_fee_santim,
    )
    row = await repo.get_any(conn, drop_id, content=True)  # B36: admin create answers the drop detail
    if row is None:  # pragma: no cover - inserted above in this transaction
        raise RuntimeError("draft vanished")
    return _view(row)


def _invalid_state(detail: str) -> ProblemError:
    return ProblemError(ErrorCode.INVALID_STATE, 409, detail)


async def lock_for_publish(conn: AsyncConnection, drop_id: uuid.UUID) -> DropView:
    row = await repo.lock_for_update(conn, drop_id)
    if row is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such drop")
    return _view(row)


async def publish(conn: AsyncConnection, drop: DropView, now: datetime, *, lead_ms: int) -> DropView:
    """DRAFT → SCHEDULED. `drop` comes from `lock_for_publish` (FOR UPDATE) and `now` is read after it;
    `lead_ms` the server's start lead (B25e)."""
    if drop.status != "DRAFT":
        raise _invalid_state(f"the drop is {drop.status}; only a DRAFT can be published")
    if to_ms(drop.start_at) <= to_ms(now):
        raise _invalid_state("the start time has passed")
    if to_ms(drop.start_at) - to_ms(now) < lead_ms:  # B25a plan D2 (the gate's 30 min before); B25e
        raise _invalid_state(
            f"publish at least {_lead_words(lead_ms)} before the start: players get notice of it"
        )
    if not drop.product.images:
        raise _invalid_state("the product has no image")
    _check_ladder(drop.ladder, drop.entry_fee_santim)
    _check_phases(drop.phases, "drop")  # B26c: an old DRAFT of 6–8 phases or a reset over 1 h: 422
    _raise_kinds(*validate_stored_kinds(drop.stored_kinds), "drop")  # none stored: named by count (D1)
    _check_schedule(drop.registration_opens_at, drop.start_at, now, "drop", lead_ms=lead_ms)
    await repo.mark_scheduled(conn, drop.id)
    await enqueue(
        conn,
        DROPS_TOPIC,
        {"type": "drop.published", "dropId": str(drop.id), "startAt": iso_ms(drop.start_at)},
    )
    row = await repo.get_any(conn, drop.id)
    if row is None:  # pragma: no cover - locked above
        raise RuntimeError("drop vanished")
    return _view(row)


async def list_all(conn: AsyncConnection) -> list[DropView]:
    return [_view(r) for r in await repo.list_all(conn)]


# ------------------------------------------------------------------ share
SHARE_TEXT: Final[dict[str, str]] = {
    # Drafts for the M6 copy review (TDD §11.3). `om` falls back to English until there is Oromo copy (§9).
    "en": "Join me on DROP: {product} goes live {when} (Addis time). Entry {fee}. The last bidder wins it!",
    "am": "DROP ላይ ይቀላቀሉኝ፦ {product} {when} (በአዲስ አበባ ሰዓት) ይጀምራል። መግቢያ {fee}። የመጨረሻው ተጫራች ያሸንፋል!",
}
FREE_TEXT: Final[dict[str, str]] = {"en": "free", "am": "ነጻ"}


def share(drop: DropView, locale: str, url_template: str) -> tuple[str, str]:
    """(url, text) for `GET /drops/{id}/share`. The link is `url_template` with the drop's code (B23e: the
    share page, `https://<SHARE_HOST>/d/<code>`)."""
    lang = locale if locale in SHARE_TEXT else "en"
    when = drop.start_at.astimezone(ADDIS_ABABA).strftime("%d/%m %H:%M")
    fee = FREE_TEXT[lang] if drop.entry_fee_santim == 0 else format_etb(drop.entry_fee_santim)
    text = SHARE_TEXT[lang].format(product=drop.product.name, when=when, fee=fee)
    return url_template.replace("{code}", drop.code), text


# ------------------------------------------------------------------ B07: lifecycle (engine, admin commands)
@dataclass(frozen=True, slots=True)
class DropForLifecycle:
    """The drop row as an engine or admin lifecycle transaction sees it under `FOR UPDATE` (B07). Clock
    columns are ms-aligned (0001 CHECKs), so `core.clock.to_ms` is exact."""

    id: uuid.UUID
    status: str
    registration_opens_at: datetime
    start_at: datetime
    ladder: tuple[Santim, ...]
    phases: tuple[Phase, ...]
    max_duration_s: int
    min_registrations: int
    entry_fee_santim: Santim
    started_at: datetime | None
    deadline_at: datetime | None
    paused_at: datetime | None
    paused_total_ms: int
    last_seq: int
    leader_user_id: uuid.UUID | None
    last_bid_hash: bytes | None
    genesis_hash: bytes | None
    closed_at: datetime | None
    phase_soon_index: int
    floor_at: datetime | None  # B21f: the drop's time floor, read with the lock; None before the start
    postponed_from_start_at: datetime | None = None  # B25 (0023): the first start, once an admin moved it


def _phases(raw: object) -> tuple[Phase, ...]:
    return tuple(Phase(int(p["from_s"]), int(p["reset_s"])) for p in _json(raw))


def _kinds(raw: object) -> tuple[PhaseKind, ...] | None:
    """B26b: the kinds the phases are served with: each item's stored `kind` (seed, and admin create since
    B26c), else `core.schedule`'s rule. Only the views read it: `hash_0` and the clock take `_phases`."""
    return phase_kinds([p.get("kind") for p in _json(raw)])


async def lock_for_lifecycle(conn: AsyncConnection, drop_id: uuid.UUID) -> DropForLifecycle | None:
    """`FOR UPDATE` on the drop (TDD §5.3: transitions serialise with bids on this row), or None if there is
    no such drop. Read the DB clock **after** this returns."""
    row = await repo.lock_for_lifecycle(conn, drop_id)
    if row is None:
        return None
    return DropForLifecycle(
        id=row.id,
        status=row.status,
        registration_opens_at=row.registration_opens_at,
        start_at=row.start_at,
        ladder=tuple(Santim(int(f)) for f in row.fee_ladder_santim),
        phases=_phases(row.phases),
        max_duration_s=int(row.max_duration_s),
        min_registrations=int(row.min_registrations),
        entry_fee_santim=Santim(int(row.entry_fee_santim)),
        started_at=row.started_at,
        deadline_at=row.deadline_at,
        paused_at=row.paused_at,
        paused_total_ms=int(row.paused_total_ms),
        last_seq=int(row.last_seq),
        leader_user_id=row.leader_user_id,
        last_bid_hash=None if row.last_bid_hash is None else bytes(row.last_bid_hash),
        genesis_hash=None if row.genesis_hash is None else bytes(row.genesis_hash),
        closed_at=row.closed_at,
        phase_soon_index=int(row.phase_soon_index),
        floor_at=row.floor_at,
        postponed_from_start_at=row.postponed_from_start_at,
    )


@dataclass(frozen=True, slots=True)
class CommandPeek:
    """An unlocked look at a drop for an admin's pause / resume / cancel / postpone request, with the DB
    clock (B25: the start and registration opening, for a postpone's checks)."""

    status: str
    deadline_at: datetime | None
    now: datetime
    start_at: datetime
    registration_opens_at: datetime


async def peek_for_command(conn: AsyncConnection, drop_id: uuid.UUID) -> CommandPeek:
    """No lock (a request changes nothing; the approval re-checks under the lock). 404 for a missing drop."""
    row = await repo.peek_command(conn, drop_id)
    if row is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such drop")
    return CommandPeek(row.status, row.deadline_at, row.now, row.start_at, row.registration_opens_at)


@dataclass(frozen=True, slots=True)
class DueDrop:
    """A SCHEDULED or LIVE drop as the engine's sweep sees it (no lock; every action re-checks under one)."""

    id: uuid.UUID
    status: str
    start_at: datetime
    started_at: datetime | None
    deadline_at: datetime | None
    paused_total_ms: int
    phases: tuple[Phase, ...]
    max_duration_s: int
    phase_soon_index: int


async def due_work(conn: AsyncConnection, scheduled_until: datetime) -> list[DueDrop]:
    """Every LIVE drop, and every SCHEDULED drop with `start_at <= scheduled_until` (B25a: no funding gate,
    so the horizon is the engine's own). Unlocked."""
    return [
        DueDrop(
            id=r.id,
            status=r.status,
            start_at=r.start_at,
            started_at=r.started_at,
            deadline_at=r.deadline_at,
            paused_total_ms=int(r.paused_total_ms),
            phases=_phases(r.phases),
            max_duration_s=int(r.max_duration_s),
            phase_soon_index=int(r.phase_soon_index),
        )
        for r in await repo.due_work(conn, scheduled_until)
    ]


def _changed(ok: bool, what: str) -> None:
    if not ok:  # the caller holds the row lock and checked the status: a miss is a caller bug
        raise RuntimeError(f"drop row did not take {what} under its own lock (caller bug)")


async def mark_live(
    conn: AsyncConnection, drop_id: uuid.UUID, started: datetime, deadline: datetime, genesis: bytes
) -> None:
    """SCHEDULED → LIVE with the start, the first deadline and the genesis hash (kept if a bid filled it);
    the time floor at the start (B21f)."""
    _changed(await repo.mark_live(conn, drop_id, started, deadline, genesis), "LIVE")


async def mark_closed(conn: AsyncConnection, drop_id: uuid.UUID, status: str, now: datetime) -> datetime:
    """LIVE → AWARDED / NO_WINNER with `closed_at = deadline_at` (TDD §5.3; only if `deadline_at <= now`).
    Returns `closed_at`."""
    if status not in ("AWARDED", "NO_WINNER"):
        raise ValueError("a close goes to AWARDED or NO_WINNER")
    closed_at = await repo.mark_closed(conn, drop_id, status, now)
    if closed_at is None:  # the caller holds the row lock and saw it due: a miss is a caller bug
        raise RuntimeError(f"drop row did not take {status} under its own lock (caller bug)")
    return closed_at


async def mark_phase_announced(conn: AsyncConnection, drop_id: uuid.UUID, index: int) -> None:
    _changed(await repo.mark_phase_announced(conn, drop_id, index), "the phase announcement")


async def mark_paused(conn: AsyncConnection, drop_id: uuid.UUID, now: datetime) -> None:
    """LIVE → PAUSED at `now`, the drop's time (B21b): `paused_at` and the time floor (B21f), which never
    moves back (plan D2)."""
    _changed(await repo.mark_paused(conn, drop_id, now), "PAUSED")


async def mark_resumed(
    conn: AsyncConnection,
    drop_id: uuid.UUID,
    *,
    paused_total_ms: int,
    deadline: datetime,
    phase_soon_index: int,
    at: datetime,
) -> None:
    """PAUSED → LIVE at `at`: the new total and deadline, and the time floor at `at` (B21f). Neither the
    deadline nor the floor moves back (plan D2)."""
    ok = await repo.mark_resumed(
        conn,
        drop_id,
        paused_total_ms=paused_total_ms,
        deadline=deadline,
        phase_soon_index=phase_soon_index,
        at=at,
    )
    _changed(ok, "LIVE (resume)")


def check_postpone_start(
    current_start_at: datetime,
    registration_opens_at: datetime,
    new_start_at: datetime,
    now: datetime,
    *,
    lead_ms: int,
) -> None:
    """B25: a postpone's new start (`core.schedule.validate_postpone`; `now` the DB clock) or 422 VALIDATION
    at `body.startAt`: later than the current start (`guardrail.start_not_later`), then admin create's
    schedule rules (`guardrail.start_not_in_future`, `guardrail.start_too_soon` at the start lead: 15 minutes,
    B25a; B25e: `lead_ms`, the server's; the registration rule holds for a later start). No cap (the owner,
    1 Dec 2026). Checked at the request and again at the approval, with the same lead."""
    code = validate_postpone(
        to_ms(current_start_at),
        to_ms(new_start_at),
        to_ms(registration_opens_at),
        to_ms(now),
        lead_ms=lead_ms,
    )
    if code == "START_NOT_LATER":
        raise _validation(
            "the new start must be later than the drop's current start",
            (("body", "startAt"), "not later than the current start", code),
        )
    if code == "START_TOO_SOON":  # B25a plan D2: players get notice of the new start; B25e: the server's lead
        lead = _lead_words(lead_ms)
        raise _validation(
            f"the new start must be at least {lead} away",
            (("body", "startAt"), f"at least {lead} ahead", code),
        )
    if code != "OK":
        _check_schedule(registration_opens_at, new_start_at, now, "body", lead_ms=lead_ms)
        raise RuntimeError(f"unhandled postpone check {code}")  # pragma: no cover - _check_schedule raised


async def move_start(
    conn: AsyncConnection, drop_id: uuid.UUID, start_at: datetime, now: datetime
) -> datetime:
    """B25: SCHEDULED, start not come, → the later `start_at` (the caller holds the row lock and checked all
    that); the first start kept (`postponed_from_start_at`, set by the first postpone). Returns the first
    start. (B25 also settled the funding gate here, `funding_checked_at`; B25a removed the gate.)"""
    first = await repo.move_start(conn, drop_id, start_at, now)
    if first is None:  # the caller holds the row lock and checked the state: a miss is a caller bug
        raise RuntimeError("drop row did not take the new start under its own lock (caller bug)")
    return first


async def mark_cancelled(conn: AsyncConnection, drop_id: uuid.UUID, reason: str, now: datetime) -> None:
    """→ CANCELLED; refused (a caller bug) for a LIVE drop whose deadline has passed at `now` (plan D10).
    The reason is public (`DropResult.cancelReason`): nothing personal."""
    problem = public_text_problem(reason)
    if problem is not None:
        raise ValueError(f"a cancel reason must not contain {problem}")
    _changed(await repo.mark_cancelled(conn, drop_id, reason, now), "CANCELLED")


async def admin_view(conn: AsyncConnection, drop_id: uuid.UUID) -> DropView:
    """Any drop, DRAFT included (admin responses), or 404."""
    row = await repo.get_any(conn, drop_id)
    if row is None:
        raise ProblemError(ErrorCode.NOT_FOUND, 404, "no such drop")
    return _view(row)


# ------------------------------------------------------------------ B08: the live gateway
@dataclass(frozen=True, slots=True)
class LiveDrop:
    """A published drop as the live snapshot shows it (B08), read without a lock, with the DB clock (`now`) of
    the same statement. Clock columns are ms-aligned (0001 CHECKs), so `core.clock.to_ms` is exact."""

    id: uuid.UUID
    status: str
    start_at: datetime
    ladder: tuple[Santim, ...]
    phases: tuple[Phase, ...]
    # B26b: one kind per phase (`core.schedule.phase_kinds`), None past five phases; never hashed
    phase_kinds: tuple[PhaseKind, ...] | None
    max_duration_s: int
    entry_fee_santim: Santim
    started_at: datetime | None
    deadline_at: datetime | None
    paused_at: datetime | None
    paused_total_ms: int
    last_seq: int
    leader_user_id: uuid.UUID | None
    closed_at: datetime | None
    now: datetime

    @property
    def max_spend_santim(self) -> Santim:
        return max_spend(self.entry_fee_santim, self.ladder)


async def live_view(conn: AsyncConnection, drop_id: uuid.UUID) -> LiveDrop | None:
    """The drop for a live snapshot, or None when REST would answer 404 (missing, DRAFT, no product image)."""
    row = await repo.live_view(conn, drop_id)
    if row is None:
        return None
    phases = _json(row.phases)  # parsed once, as in `_view`
    return LiveDrop(
        id=row.id,
        status=row.status,
        start_at=row.start_at,
        ladder=tuple(Santim(int(f)) for f in row.fee_ladder_santim),
        phases=_phases(phases),
        phase_kinds=_kinds(phases),
        max_duration_s=int(row.max_duration_s),
        entry_fee_santim=Santim(int(row.entry_fee_santim)),
        started_at=row.started_at,
        deadline_at=row.deadline_at,
        paused_at=row.paused_at,
        paused_total_ms=int(row.paused_total_ms),
        last_seq=int(row.last_seq),
        leader_user_id=row.leader_user_id,
        closed_at=row.closed_at,
        now=row.now,
    )


@dataclass(frozen=True, slots=True)
class RunningDrop:
    """A LIVE or PAUSED drop's phase inputs (B09: no top-ups in its final phase, PRD §7.2)."""

    id: uuid.UUID
    phases: tuple[Phase, ...]
    started_at: datetime
    paused_at: datetime | None  # set only while PAUSED: the phase stands still
    paused_total_ms: int


async def running(conn: AsyncConnection) -> list[RunningDrop]:
    """Every LIVE and PAUSED drop, without a lock (a pre-check, never a bid decision)."""
    return [
        RunningDrop(
            id=r.id,
            phases=_phases(r.phases),
            started_at=r.started_at,
            paused_at=r.paused_at if r.status == "PAUSED" else None,
            paused_total_ms=int(r.paused_total_ms),
        )
        for r in await repo.running(conn)
    ]


async def not_ended(conn: AsyncConnection) -> dict[uuid.UUID, str]:
    """B16e: the status of every drop that hasn't ended (SCHEDULED, the old POSTPONED, LIVE, PAUSED), without
    a lock (the rename's read; it locks what it keeps with `lock_for_registration` and reads again after its
    user lock)."""
    return {r.id: str(r.status) for r in await repo.not_ended(conn)}


async def product_names(conn: AsyncConnection, drop_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
    """The product of each drop (B09 wallet history labels). Unknown ids are left out."""
    if not drop_ids:
        return {}
    return {r.id: str(r.name) for r in await repo.product_names(conn, list(drop_ids))}


# ------------------------------------------------------------------ B10: claims and notifications
@dataclass(frozen=True, slots=True)
class AwardedDrop:
    """A drop under the claim flow's `FOR UPDATE` (status AWARDED, or FULFILLED / FORFEITED once the claim
    ended)."""

    id: uuid.UUID
    status: str
    product_name: str


async def lock_awarded(conn: AsyncConnection, drop_id: uuid.UUID) -> AwardedDrop | None:
    """The drop's `FOR UPDATE` for a claim change (lock order: drop → award → claim)."""
    row = await repo.lock_awarded(conn, drop_id)
    return None if row is None else AwardedDrop(row.id, str(row.status), str(row.product_name))


async def mark_claim_ended(
    conn: AsyncConnection, drop_id: uuid.UUID, status: Literal["FULFILLED", "FORFEITED"]
) -> None:
    """AWARDED → FULFILLED (delivered) or FORFEITED (the 0005 status guard allows both), under the drop's
    lock."""
    if not await repo.mark_claim_ended(conn, drop_id, status):
        raise RuntimeError("the drop is not AWARDED")  # pragma: no cover - checked under the lock


@dataclass(frozen=True, slots=True)
class NoticeDrop:
    """What a notice says about a drop: its product, start and entry fee (B10 notifications), and its code
    (B22a: the inbox's `dropCode`)."""

    id: uuid.UUID
    status: str
    start_at: datetime
    entry_fee_santim: Santim
    product_name: str
    code: str
    postponed_from_start_at: datetime | None = None  # B25: an admin moved its start (the reminder's ref)


async def notice_info(conn: AsyncConnection, drop_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, NoticeDrop]:
    if not drop_ids:
        return {}
    rows = await repo.notice_info(conn, sorted(set(drop_ids)))
    return {
        r.id: NoticeDrop(
            r.id,
            str(r.status),
            r.start_at,
            Santim(int(r.entry_fee_santim)),
            str(r.product_name),
            str(r.code),
            r.postponed_from_start_at,
        )
        for r in rows
    }


async def starting_soon(
    conn: AsyncConnection, now: datetime, lead: timedelta
) -> list[tuple[uuid.UUID, datetime]]:
    """SCHEDULED drops starting in `(now, now + lead]`, soonest first (the reminders' scan)."""
    return [(r.id, r.start_at) for r in await repo.starting_soon(conn, now, now + lead)]
