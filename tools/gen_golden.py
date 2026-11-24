"""Reference implementation that generates the golden test CSVs in contracts/golden/.

These CSVs are the contract shared by BOTH repos:
  - drop-backend: app/core must reproduce every row (pytest parametrized over the CSV).
  - drop-frontend: packages/core-ts must reproduce clock_cases + fee_ladder_cases
    (so the countdown, phase badge and "next bid" hint match the server exactly).

Run:  python tools/gen_golden.py [--out DIR]   (default: writes contracts/golden/*.csv)
Never edit the CSVs by hand. Change the rules here, regenerate, and bump contracts/CHANGELOG.md.

All money is integer santim (1 ETB = 100 santim). All times are integer milliseconds.
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "contracts" / "golden"

DEFAULT_PHASES = [  # (from_s elapsed since start, reset_s)
    (0, 300),
    (1200, 180),
    (2100, 60),
    (2700, 30),
]
DEFAULT_LADDER_ETB = [2, 3, 5, 8, 10, 15, 20, 25, 30, 40]
DEFAULT_ENTRY_ETB = 10
MAX_DURATION_S = 10_800


# ---------------------------------------------------------------- clock
def reset_seconds(elapsed_ms: int, phases=DEFAULT_PHASES) -> int:
    elapsed_s = elapsed_ms // 1000
    reset = phases[0][1]
    for from_s, r in phases:
        if elapsed_s >= from_s:
            reset = r
    return reset


def new_deadline(
    started_at: int,
    paused_total_ms: int,
    current_deadline: int,
    now: int,
    phases=DEFAULT_PHASES,
    max_duration_s: int = MAX_DURATION_S,
) -> tuple[int, int]:
    """Deadline after an accepted bid at `now`. Returns (reset_s, new_deadline). All ms."""
    elapsed = (now - started_at) - paused_total_ms
    r = reset_seconds(elapsed, phases)
    hard_stop = started_at + paused_total_ms + max_duration_s * 1000
    return r, min(max(current_deadline, now + r * 1000), hard_stop)


def clock_cases():
    S = 0  # started_at
    rows = []

    def add(name, paused, cur, now, note):
        r, nd = new_deadline(S, paused, cur, now)
        rows.append(
            dict(
                case=name,
                started_at_ms=S,
                paused_total_ms=paused,
                current_deadline_ms=cur,
                now_ms=now,
                expected_reset_s=r,
                expected_new_deadline_ms=nd,
                note=note,
            )
        )

    add("warmup_first_bid", 0, 300_000, 10_000, "phase 1 reset 5:00")
    add("warmup_late", 0, 1_250_000, 1_199_999, "still phase 1 at 19:59.999")
    add(
        "heating_boundary",
        0,
        1_400_000,
        1_200_000,
        "phase 2 starts exactly at 20:00; current deadline later so kept",
    )
    add("heating_reset", 0, 1_210_000, 1_205_000, "phase 2 reset 3:00")
    add(
        "never_shorten",
        0,
        1_500_000,
        1_210_000,
        "phase 2 reset 3:00 would be earlier than current; keep current",
    )
    add("hot_reset", 0, 2_130_000, 2_120_000, "phase 3 reset 1:00")
    add("final_reset", 0, 2_710_000, 2_705_000, "phase 4 reset 0:30")
    add("final_late", 0, 7_000_000, 6_999_000, "phase 4 later in drop")
    add("paused_shifts_phase", 300_000, 1_450_000, 1_400_000, "5 min paused: elapsed 18:20 -> phase 1")
    add("hard_stop_caps", 0, 10_790_000, 10_785_000, "near 3h safety stop: capped at 10_800_000")
    add("hard_stop_with_pause", 600_000, 11_390_000, 11_385_000, "pause extends hard stop by 10 min")
    return rows


def resume_deadline(
    started_at: int,
    paused_total_ms: int,
    paused_at: int,
    deadline_at: int,
    now: int,
    phases=DEFAULT_PHASES,
    max_duration_s: int = MAX_DURATION_S,
) -> tuple[int, int]:
    """B07 (TDD §5.3, capped at the hard stop: B02 C8). A drop paused at `paused_at` resumes at `now`.
    Returns (paused_total_ms after, deadline after). The reset is the one of the phase the drop was paused in
    (paused time is excluded, so the phase stands still). All ms."""
    total = paused_total_ms + (now - paused_at)
    remaining = max(deadline_at - paused_at, 0)
    r = reset_seconds(paused_at - started_at - paused_total_ms, phases)
    hard_stop = started_at + total + max_duration_s * 1000
    return total, min(now + max(remaining, r * 1000), hard_stop)


def resume_cases():
    S = 0  # started_at
    rows = []

    def add(name, paused_total, paused_at, deadline, now, note):
        total, nd = resume_deadline(S, paused_total, paused_at, deadline, now)
        rows.append(
            dict(
                case=name,
                started_at_ms=S,
                paused_total_ms=paused_total,
                paused_at_ms=paused_at,
                deadline_at_ms=deadline,
                now_ms=now,
                expected_paused_total_ms=total,
                expected_deadline_ms=nd,
                note=note,
            )
        )

    add(
        "short_left_full_reset",
        0,
        600_000,
        610_000,
        900_000,
        "10 s left in warm-up: resume gives a full 5:00",
    )
    add(
        "long_left_kept",
        0,
        1_300_000,
        1_550_000,
        1_600_000,
        "heating (3:00) with 4:10 left from a warm-up bid: keep 4:10",
    )
    add(
        "phase_frozen_at_pause",
        0,
        1_199_000,
        1_210_000,
        1_499_000,
        "paused 1 s before heating: the warm-up reset applies",
    )
    add(
        "second_pause_adds_up",
        300_000,
        1_400_000,
        1_450_000,
        1_700_000,
        "5 min already paused, 18:20 live at the pause: warm-up 5:00",
    )
    add(
        "deadline_passed_while_paused",
        0,
        2_750_000,
        2_760_000,
        2_900_000,
        "final phase, 10 s left; the old deadline passed while paused",
    )
    add(
        "same_ms_resume",
        0,
        600_000,
        610_000,
        600_000,
        "resumed in the same ms: nothing paused, still a full reset",
    )
    add(
        "capped_at_hard_stop",
        0,
        10_790_000,
        10_795_000,
        10_800_000,
        "10 s of live time before the safety stop: capped",
    )
    add(
        "capped_after_earlier_pauses",
        600_000,
        11_380_000,
        11_390_000,
        11_500_000,
        "pauses push the stop: capped at it",
    )
    return rows


def phase_index(elapsed_ms: int, phases=DEFAULT_PHASES) -> int:
    idx = 0
    for i, (from_s, _) in enumerate(phases):
        if elapsed_ms // 1000 >= from_s:
            idx = i
    return idx


def phase_cases():
    rows = []
    for elapsed_ms in [
        0,
        59_999,
        1_199_999,
        1_200_000,
        2_099_999,
        2_100_000,
        2_699_999,
        2_700_000,
        10_000_000,
    ]:
        rows.append(
            dict(
                elapsed_ms=elapsed_ms,
                expected_phase_index=phase_index(elapsed_ms),
                expected_reset_s=reset_seconds(elapsed_ms),
            )
        )
    return rows


# ---------------------------------------------------------------- fees
def validate_ladder(ladder_etb: list[int], entry_etb: int) -> str:
    """Returns 'OK' or the first guardrail broken."""
    if not 1 <= len(ladder_etb) <= 10:
        return "LADDER_LENGTH"
    if any(f <= 0 for f in ladder_etb):
        return "FEE_NOT_POSITIVE"
    if max(ladder_etb) > 50:
        return "FEE_ABOVE_50"
    for a, b in zip(ladder_etb, ladder_etb[1:]):
        if b < a:
            return "NOT_NON_DECREASING"
        if b * 10 > a * 17:  # b > 1.7a, integer-safe
            return "STEP_ABOVE_1_7X"
    if not 0 <= entry_etb <= 50:
        return "ENTRY_OUT_OF_RANGE"
    if entry_etb + sum(ladder_etb) > 200:
        return "TOTAL_ABOVE_200"
    return "OK"


def fee_ladder_cases():
    rows = []
    cum = DEFAULT_ENTRY_ETB * 100
    for i, f in enumerate(DEFAULT_LADDER_ETB, start=1):
        cum += f * 100
        nxt = DEFAULT_LADDER_ETB[i] * 100 if i < len(DEFAULT_LADDER_ETB) else ""
        rows.append(
            dict(bid_number=i, fee_santim=f * 100, next_fee_santim=nxt, cumulative_with_entry_santim=cum)
        )
    return rows


def ladder_validation_cases():
    cases = [
        ("default", DEFAULT_LADDER_ETB, 10),
        ("free_entry", DEFAULT_LADDER_ETB, 0),
        ("doubling_proposal", [1, 5, 10, 20, 40, 80, 160, 320, 640, 1280], 0),
        ("demo_ladder", [1, 5, 10, 25, 50, 100, 250, 500, 1000, 3000], 0),
        ("step_too_big", [2, 4], 10),
        ("three_to_five_ok", [3, 5], 0),
        ("step_1_8x", [10, 18], 0),
        ("decreasing", [5, 3], 0),
        ("total_201", [20, 30, 40, 50, 50], 11),
        ("total_200", [20, 30, 40, 50, 50], 10),
        ("entry_too_high", [2, 3], 60),
        ("eleven_bids", [1] * 11, 0),
        ("zero_fee", [0, 1], 0),
    ]
    return [
        dict(case=n, ladder_etb=" ".join(map(str, l)), entry_etb=e, expected=validate_ladder(l, e))
        for n, l, e in cases
    ]


# ---------------------------------------------------------------- limits
def limit_check(daily_limit: int, today_spent: int, monthly_limit: int, month_spent: int, charge: int) -> str:
    if today_spent + charge > daily_limit:
        return "LIMIT_REACHED_DAILY"
    if month_spent + charge > monthly_limit:
        return "LIMIT_REACHED_MONTHLY"
    return "OK"


def limits_cases():
    D, M = 30_000, 200_000
    data = [
        ("fresh", 0, 0, 200),
        ("exactly_daily", 29_000, 50_000, 1_000),
        ("over_daily_by_1", 29_001, 50_000, 1_000),
        ("monthly_hits_first", 1_000, 199_500, 1_000),
        ("entry_counts", 29_500, 0, 1_000),
        ("near_80pct_ok", 24_000, 0, 500),
    ]
    return [
        dict(
            case=n,
            daily_limit_santim=D,
            today_spent_santim=t,
            monthly_limit_santim=M,
            month_spent_santim=m,
            charge_santim=c,
            expected=limit_check(D, t, M, m, c),
        )
        for n, t, m, c in data
    ]


# ---------------------------------------------------------------- hash chain
def h0(drop_id: str, start_at_iso: str, ladder_santim: list[int], phases=DEFAULT_PHASES) -> str:
    canon = "|".join(
        [
            drop_id,
            start_at_iso,
            ",".join(map(str, ladder_santim)),
            json.dumps([list(p) for p in phases], separators=(",", ":")),
        ]
    )
    return hashlib.sha256(canon.encode()).hexdigest()


def hn(prev_hex: str, drop_id: str, seq: int, handle: str, bid_number: int, accepted_at_iso: str) -> str:
    canon = "|".join([prev_hex, drop_id, str(seq), handle, str(bid_number), accepted_at_iso])
    return hashlib.sha256(canon.encode()).hexdigest()


def hash_chain_cases():
    drop = "0192f3a0-0000-7000-8000-000000000001"
    start = "2026-12-01T17:00:00.000Z"
    ladder = [f * 100 for f in DEFAULT_LADDER_ETB]
    prev = h0(drop, start, ladder)
    rows = [dict(seq=0, handle="", bid_number="", accepted_at="", prev_hash="", expected_hash=prev)]
    bids = [
        (1, "Abel_77", 1, "2026-12-01T17:00:12.345Z"),
        (2, "Meron_19", 1, "2026-12-01T17:01:03.001Z"),
        (3, "Abel_77", 2, "2026-12-01T17:03:59.999Z"),
    ]
    for seq, handle, bn, at in bids:
        h = hn(prev, drop, seq, handle, bn, at)
        rows.append(
            dict(seq=seq, handle=handle, bid_number=bn, accepted_at=at, prev_hash=prev, expected_hash=h)
        )
        prev = h
    return rows, drop, start


# ---------------------------------------------------------------- daily root (B11)
def daily_root(final_hashes: list[str]) -> str:
    """sha256 of the drops' final hashes (lowercase hex) sorted ascending and joined with "|"."""
    return hashlib.sha256("|".join(sorted(final_hashes)).encode()).hexdigest()


def daily_root_cases():
    chain, drop, start = hash_chain_cases()
    genesis = chain[0]["expected_hash"]
    finals = [
        r["expected_hash"] for r in chain[1:]
    ]  # three heads of chains (their order in the file is unsorted)
    other = h0("0192f3a0-0000-7000-8000-000000000002", start, [f * 100 for f in DEFAULT_LADDER_ETB])
    cases = [
        ("empty_day", []),
        ("one_drop", [finals[-1]]),
        ("no_winner_genesis", [genesis]),
        ("three_unsorted", [finals[1], finals[2], finals[0]]),
        ("winner_and_no_winner", [finals[-1], other]),
    ]
    return [dict(case=name, final_hashes=" ".join(hs), expected_root=daily_root(hs)) for name, hs in cases]


def write(name: str, rows: list[dict], header_comment: str | None = None):
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / name
    with p.open("w", newline="") as f:
        if header_comment:
            f.write(f"# {header_comment}\n")
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {p.relative_to(OUT.parent.parent)} ({len(rows)} rows)")


if __name__ == "__main__":
    import argparse

    _ap = argparse.ArgumentParser(description="Generate contracts/golden/*.csv")
    _ap.add_argument("--out", type=Path, default=OUT, help="output dir (default: contracts/golden)")
    OUT = _ap.parse_args().out.resolve()
    write(
        "clock_cases.csv",
        clock_cases(),
        "phases=[(0,300),(1200,180),(2100,60),(2700,30)] max_duration_s=10800; new=min(max(cur,now+reset),hard_stop)",
    )
    write("phase_cases.csv", phase_cases(), "phase index and reset by elapsed ms (pauses already excluded)")
    write(
        "resume_cases.csv",
        resume_cases(),
        "phases=[(0,300),(1200,180),(2100,60),(2700,30)] max_duration_s=10800; "
        "total=paused_total+(now-paused_at); new=min(now+max(deadline-paused_at,reset_at_pause),hard_stop(total))",
    )
    write(
        "fee_ladder_cases.csv",
        fee_ladder_cases(),
        "default ladder ETB 2,3,5,8,10,15,20,25,30,40; entry ETB 10",
    )
    write(
        "ladder_validation_cases.csv",
        ladder_validation_cases(),
        "guardrails: 1-10 bids, fee 1..50 ETB, non-decreasing, step<=1.7x, entry 0..50, entry+ladder<=200 ETB",
    )
    write("limits_cases.csv", limits_cases(), "daily checked before monthly; entry fees count")
    rows, drop, start = hash_chain_cases()
    write(
        "hash_chain_cases.csv",
        rows,
        f"drop_id={drop} start_at={start} h0=sha256(drop|start|ladder_santim_csv|phases_json) "
        "hn=sha256(prev|drop|seq|handle|bid_number|accepted_at_iso_ms)",
    )
    write(
        "daily_root_cases.csv",
        daily_root_cases(),
        "root=sha256('|'.join(sorted(final_hashes))) on lowercase hex, utf-8; final_hashes space-separated "
        "in the given (unsorted) order; an empty day is sha256('')",
    )
