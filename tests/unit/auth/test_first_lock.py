"""B21h part A (the code check): verify and sign-up take their row `FOR UPDATE NOWAIT` as the first thing in
their transaction, so a repeat while the first request with its key runs (verify: or any other check of the
number) answers 503 at once. A plain `FOR UPDATE` would end in the same 503 after the 2 s `lock_timeout` (the
same SQLSTATE and body): the race tests (`tests/concurrency/test_key_in_progress.py`) tell the two apart only
by outcome, and are slow, so the statements and their order are pinned here too (sign-up's SQL in
`test_signup_repo.py`)."""

from __future__ import annotations

import ast
import inspect
import textwrap
from collections.abc import Callable
from typing import Any

from app.modules.auth import otp, otp_repo, signup


def _awaits(fn: Callable[..., Any]) -> tuple[list[str], list[str]]:
    """The awaits before the function's `async with tx(...)` and inside it, as source, in source order
    (concurrency NIT 2: an AST walk, so a wrapped or connection-less await is seen too)."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    (block,) = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncWith)
        and any(
            isinstance(i.context_expr, ast.Call) and ast.unparse(i.context_expr.func) == "tx"
            for i in node.items
        )
    ]
    found = sorted(
        (n for n in ast.walk(tree) if isinstance(n, ast.Await)), key=lambda n: (n.lineno, n.col_offset)
    )
    end = block.end_lineno or block.lineno
    before = [ast.unparse(n.value) for n in found if n.lineno < block.lineno]
    inside = [ast.unparse(n.value) for n in found if block.lineno <= n.lineno <= end]
    return before, inside


def test_the_number_lock_never_waits() -> None:
    sql = " ".join(str(otp_repo._LOCK_NOWAIT_SQL).split())
    assert sql.endswith("FROM otp_numbers WHERE phone_hash = :p FOR UPDATE NOWAIT")


def test_verify_takes_the_number_row_nowait_first() -> None:
    before, inside = _awaits(otp.verify_code)
    assert before == []  # nothing awaited before its one transaction
    # the DB clock (no lock), then the number's row, NOWAIT, before anything else
    assert inside[:2] == ["db_now_ms(conn)", "otp_repo.lock_number(conn, phone_hash, nowait=True)"], inside


def test_signup_takes_the_token_row_nowait_first() -> None:
    before, inside = _awaits(signup.signup)
    assert before == []
    assert inside[0] == "signup_repo.lock_by_hash(conn, token_hash)", inside
