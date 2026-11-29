"""B21h part A (the code check): verify takes the number's row `FOR UPDATE NOWAIT`, so a repeat while the
first request with its key runs (or any other check of the number) answers 503 at once. A plain `FOR UPDATE`
would end in the same 503 after the 2 s `lock_timeout` (the same SQLSTATE), so a race test can't tell the two
apart: the statement and its use are pinned here, as sign-up's are in `test_signup_repo.py`."""

from __future__ import annotations

import inspect

from app.modules.auth import otp, otp_repo


def test_the_number_lock_never_waits() -> None:
    sql = " ".join(str(otp_repo._LOCK_NOWAIT_SQL).split())
    assert sql.endswith("FROM otp_numbers WHERE phone_hash = :p FOR UPDATE NOWAIT")


def test_verify_takes_the_nowait_lock_first() -> None:
    source = inspect.getsource(otp.verify_code)
    calls = [line.strip() for line in source.splitlines() if "await " in line and "conn" in line]
    # inside its one transaction: the DB clock (no lock), then the number's row, NOWAIT, before anything else
    assert calls[0] == "now = await db_now_ms(conn)", calls
    assert calls[1] == "row = await otp_repo.lock_number(conn, phone_hash, nowait=True)", calls
