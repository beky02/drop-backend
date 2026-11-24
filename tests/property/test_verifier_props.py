"""B11 criterion 1 (properties): the standalone verifier is a faithful copy of `app/core/hashchain.py`, and
any single edit of a log (one cell, or a row deleted, duplicated or swapped) is caught, either in the chain or
as a head that is no longer the published final hash."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from hypothesis import given
from hypothesis import strategies as st

from app.core.clock import Phase
from app.core.hashchain import daily_root, h0, hn, iso_ms
from app.core.money import Santim
from tests.property._settings import PROPERTY
from tests.property._strategies import canonical_handles, valid_phases
from tools import verify_daily_root as root_tool
from tools import verify_hash_chain as tool

_LO, _HI = datetime(2000, 1, 1), datetime(2099, 1, 1)  # noqa: DTZ001 - Hypothesis wants naive bounds
times = st.datetimes(_LO, _HI, timezones=st.just(UTC))
ladders = st.lists(st.integers(1, 5000), min_size=1, max_size=10)
drop_ids = st.uuids().map(str)


def _terms(drop: str, start: str, ladder: list[int], phases: tuple[Phase, ...]) -> tool.Terms:
    return tool.parse_terms(
        drop, start, ",".join(map(str, ladder)), json.dumps([[p.from_s, p.reset_s] for p in phases])
    )


@PROPERTY
@given(drop_ids, times, ladders, valid_phases())
def test_standalone_h0_matches_core(
    drop: str, start: datetime, ladder: list[int], phases: tuple[Phase, ...]
) -> None:
    at = iso_ms(start)
    assert tool.h0(_terms(drop, at, ladder, phases)) == h0(drop, at, tuple(Santim(f) for f in ladder), phases)


@PROPERTY
@given(
    st.binary(min_size=32, max_size=32),
    drop_ids,
    st.integers(1, 10**6),
    canonical_handles(),
    st.integers(1, 10),
    times,
)
def test_standalone_hn_matches_core(
    prev: bytes, drop: str, seq: int, handle: str, bid: int, at: datetime
) -> None:
    assert tool.is_canonical_handle(handle)
    assert tool.hn(prev.hex(), drop, seq, handle, bid, iso_ms(at)) == hn(
        prev.hex(), drop, seq, handle, bid, iso_ms(at)
    )


@PROPERTY
@given(st.lists(st.binary(min_size=32, max_size=32).map(bytes.hex), max_size=30, unique=True))
def test_standalone_daily_root_matches_core(hashes: list[str]) -> None:
    assert root_tool.daily_root(hashes) == daily_root(hashes)


@st.composite
def logs(draw: st.DrawFn) -> tuple[tool.Terms, list[list[str]], str]:
    """A valid log.csv built with core (header, genesis, 0-30 bids): times never going down and never before
    the start, each of up to 4 handles bidding 1, 2, 3 … (at most 10). Returns the terms, rows and head."""
    drop, ladder, phases = draw(drop_ids), draw(ladders), draw(valid_phases())
    start_dt = draw(times)
    start = iso_ms(start_dt)
    terms = _terms(drop, start, ladder, phases)
    prev = h0(drop, start, tuple(Santim(f) for f in ladder), phases)
    rows = [list(tool.HEADER), ["0", "", "", "", "", prev]]
    handles = draw(st.lists(canonical_handles(), min_size=1, max_size=4, unique=True))
    offsets = sorted(draw(st.lists(st.integers(0, 10**9), max_size=30)))
    used = dict.fromkeys(handles, 0)
    for seq, offset in enumerate(offsets, start=1):
        free = [h for h in handles if used[h] < 10]
        if not free:
            break
        handle = draw(st.sampled_from(free))
        used[handle] += 1
        at = iso_ms(start_dt + timedelta(milliseconds=offset))
        digest = hn(prev, drop, seq, handle, used[handle], at)
        rows.append([str(seq), handle, str(used[handle]), at, prev, digest])
        prev = digest
    return terms, rows, prev


@PROPERTY
@given(logs())
def test_valid_logs_verify(log: tuple[tool.Terms, list[list[str]], str]) -> None:
    terms, rows, head = log
    result = tool.verify(rows, terms)
    assert (result.ok, result.final_hash, result.bids) == (True, head, len(rows) - 2)


@PROPERTY
@given(logs(), st.data())
def test_any_single_edit_fails(log: tuple[tool.Terms, list[list[str]], str], data: st.DataObject) -> None:
    terms, rows, head = log
    body = [list(r) for r in rows[1:]]
    kind = data.draw(st.sampled_from(["cell", "delete", "duplicate", "swap"]))
    i = data.draw(st.integers(0, len(body) - 1))
    if kind == "cell":
        c = data.draw(st.integers(0, len(tool.HEADER) - 1))
        old = body[i][c]
        new = data.draw(st.text(min_size=0, max_size=70).filter(lambda v: v != old))
        body[i][c] = new
    elif kind == "delete":
        del body[i]
    elif kind == "duplicate":
        body.insert(i, list(body[i]))
    elif len(body) > 1:
        j = (i + 1) % len(body)
        body[i], body[j] = body[j], body[i]
    else:  # one row can't be swapped: change its hash instead
        body[0][5] = "0" * 64 if body[0][5] != "0" * 64 else "1" * 64
    result = tool.verify([rows[0], *body], terms)
    assert not result.ok or result.final_hash != head
