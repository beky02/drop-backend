"""B13a criterion 3: the scan finds every clock read and deadline in a test, however it is spelled, and only
an exact `pytest.mark.perf` exempts one (B13's saw only direct `time.monotonic()` / `time.perf_counter()`)."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tools import timing_scan
from tools.timing_scan import Found, Timed

REL = "tests/unit/test_x.py"


def _found(src: str, rel: str = REL, modules: tuple[str, ...] = ()) -> dict[str, Found]:
    return {
        name.split("::", 1)[1]: found
        for name, found in timing_scan.scan_source(rel, textwrap.dedent(src), modules).items()
    }


def _hits(src: str) -> dict[str, frozenset[str]]:
    return {name: f.hits for name, f in _found(src).items() if f.hits}


# ---------------------------------------------------------------- clock reads
@pytest.mark.parametrize(
    ("src", "hit"),
    [
        ("import time\ndef test_a():\n    time.monotonic()\n", "clock:monotonic"),
        ("import time as t\ndef test_a():\n    t.perf_counter()\n", "clock:perf_counter"),
        ("from time import monotonic as m\ndef test_a():\n    m()\n", "clock:monotonic"),
        ("from time import perf_counter_ns\ndef test_a():\n    perf_counter_ns()\n", "clock:perf_counter_ns"),
        ("import time\ndef test_a():\n    time.time_ns()\n", "clock:time_ns"),
        ("import time\ndef test_a():\n    time.monotonic_ns()\n", "clock:monotonic_ns"),
        ("import time\ndef test_a():\n    time.time()\n", "clock:time"),
        ("def test_a():\n    import time\n    time.process_time()\n", "clock:process_time"),
        ("import asyncio\nasync def test_a():\n    asyncio.get_running_loop().time()\n", "loop.time"),
        ("def test_a(loop):\n    loop.time()\n", "loop.time"),
        ("from datetime import UTC, datetime\ndef test_a():\n    datetime.now(UTC)\n", "now"),
        ("import datetime as dt\ndef test_a():\n    dt.datetime.now()\n", "now"),
        ("from datetime import date\ndef test_a():\n    date.today()\n", "now"),
    ],
)
def test_finds_every_clock_read(src: str, hit: str) -> None:
    assert hit in _hits(src)["test_a"]


# ---------------------------------------------------------------- deadlines
@pytest.mark.parametrize(
    ("src", "hit"),
    [
        ("import asyncio\nasync def test_a(f):\n    await asyncio.wait_for(f(), 2)\n", "deadline:wait_for"),
        ("import asyncio\nasync def test_a(f):\n    await asyncio.wait_for(f(), timeout=2)\n", "kw:timeout"),
        (
            "import asyncio\nasync def test_a():\n    async with asyncio.timeout(1):\n        pass\n",
            "deadline:timeout",
        ),
        ("async def test_a(c, p):\n    await c.wait_for(p, within=5)\n", "kw:within"),
        ("async def test_a(e, c):\n    await sampler(e, within_s=5.0)(c)\n", "kw:within_s"),  # B18
        ("def test_a(rig):\n    rig.start(webhook_read_timeout_s=0.3)\n", "kw:webhook_read_timeout_s"),
        ("def test_a(proc):\n    proc.wait(5)\n", "deadline:wait"),
        ("def test_a(proc, LIMIT):\n    proc.wait(LIMIT)\n", "deadline:wait"),
        (
            "from asyncio import wait_for as wf\nasync def test_a(f):\n    await wf(f(), 2)\n",
            "deadline:wait_for",
        ),
        ("def test_a(sock):\n    sock.settimeout(1)\n", "deadline:settimeout"),
        (
            "import anyio\nasync def test_a():\n    with anyio.fail_after(1):\n        pass\n",
            "deadline:fail_after",
        ),
        ("def test_a(c):\n    c.execute(\"SELECT now() + '500 ms'::interval\")\n", "interval"),
        ('def test_a(c):\n    c.execute("SELECT now() - make_interval(secs => :s)")\n', "interval"),
        (
            "def test_a(c):\n"
            "    c.execute(\"UPDATE drops SET deadline_at = now() + interval '700 milliseconds'\")\n",
            "interval",
        ),
        ("def test_a(c):\n    c.execute(\"SELECT now() - interval '1 second'\")\n", "interval"),
        ("def test_a(c):\n    c.execute(\"SELECT now() + interval '179 min 50 s'\")\n", "interval"),
        (
            "from datetime import timedelta\ndef test_a(live_drop):\n"
            "    live_drop(deadline_in=timedelta(milliseconds=800))\n",
            "timedelta",
        ),
        (
            "from datetime import timedelta\ndef test_a(live_drop):\n"
            "    live_drop(started_ago=timedelta(seconds=1))\n",
            "timedelta",
        ),
        (
            "from datetime import timedelta\ndef test_a(a, b):\n"
            "    assert a - b < timedelta(milliseconds=500)\n",
            "timedelta",
        ),
    ],
)
def test_finds_every_deadline(src: str, hit: str) -> None:
    assert hit in _hits(src)["test_a"]


@pytest.mark.parametrize(
    "src",
    [
        "from datetime import timedelta\ndef test_a(f):\n    f(start_in=timedelta(hours=2))\n",
        "from datetime import timedelta\ndef test_a():\n    step = timedelta(seconds=5)\n",
        "def test_a(c):\n    c.execute(\"SELECT now() + interval '2 hours'\")\n",
        "def test_a(c):\n    c.execute(\"SELECT now() + interval '5 minutes'\")\n",
        "def test_a(event):\n    event.wait()\n",
        "import asyncio\nasync def test_a(tasks):\n    await asyncio.wait(tasks)\n",  # waits for tasks
        "def test_a(x):\n    x.time(1)\n",
        "import asyncio\nasync def test_a():\n    await asyncio.sleep(0.1)\n",  # D2 = A: sleeps are out
        "async def test_a(wait):\n    await wait(0.06)\n",  # a test's own sleep helper, not Popen.wait
        "def test_a(settings):\n    settings(max_examples=5, deadline=None)\n",  # Hypothesis: no deadline
        'def test_a(bid):\n    bid(3, deadline="2026-11-22T10:09:00.000Z")\n',  # a value, not a timeout
    ],
)
def test_ignores_what_is_no_clock_or_deadline(src: str) -> None:
    assert _hits(src) == {}


# ---------------------------------------------------------------- what exempts
def test_perf_mark_on_the_function_exempts() -> None:
    found = _found("import pytest, time\n@pytest.mark.perf\ndef test_a():\n    time.monotonic()\n")
    assert found["test_a"].perf and found["test_a"].hits


@pytest.mark.parametrize(
    "decorator",
    ['@pytest.mark.usefixtures("perf_db")', "@pytest.mark.perfect", '@pytest.mark.parametrize("perf", [1])'],
)
def test_only_an_exact_perf_mark_exempts(decorator: str) -> None:
    found = _found(f"import pytest, time\n{decorator}\ndef test_a(perf=1):\n    time.monotonic()\n")
    assert not found["test_a"].perf


@pytest.mark.parametrize(
    "decorator",
    [
        '@pytest.mark.parametrize("x", [pytest.param(1, marks=pytest.mark.perf), 2])',  # one case only
        '@pytest.mark.skipif(False, reason="perf")',
    ],
)
def test_a_perf_mark_inside_another_doesnt_exempt(decorator: str) -> None:
    found = _found(f"import pytest, time\n{decorator}\ndef test_a(x=1):\n    time.monotonic()\n")
    assert not found["test_a"].perf


def test_a_conditional_module_mark_doesnt_exempt() -> None:
    src = (
        "import pytest, time\npytestmark = pytest.mark.perf if X else pytest.mark.slow\n"
        "def test_a():\n    time.monotonic()\n"
    )
    assert not _found(src)["test_a"].perf


@pytest.mark.parametrize(
    "marks", ["pytest.mark.perf", "[pytest.mark.slow, pytest.mark.perf]", "(pytest.mark.perf,)"]
)
def test_module_perf_mark_exempts(marks: str) -> None:
    found = _found(f"import pytest, time\npytestmark = {marks}\ndef test_a():\n    time.monotonic()\n")
    assert found["test_a"].perf


def test_module_marks_without_perf_dont_exempt() -> None:
    src = "import pytest, time\npytestmark = pytest.mark.slow\ndef test_a():\n    time.monotonic()\n"
    found = _found(src)
    assert not found["test_a"].perf


@pytest.mark.parametrize(
    "header", ["@pytest.mark.perf\nclass TestA:\n", "class TestA:\n    pytestmark = pytest.mark.perf\n"]
)
def test_class_perf_mark_exempts_its_methods(header: str) -> None:
    found = _found(f"import pytest, time\n{header}    def test_b(self):\n        time.monotonic()\n")
    assert found["TestA.test_b"].perf


# ---------------------------------------------------------------- where a finding belongs
def test_a_nested_function_belongs_to_the_function_around_it() -> None:
    found = _found(
        "import time\nasync def test_a():\n"
        "    async def inner():\n        time.monotonic()\n    await inner()\n"
    )
    assert "clock:monotonic" in found["test_a"].hits
    assert not any("inner" in name for name in found)


def test_a_method_is_named_with_its_class() -> None:
    found = _found("class Client:\n    async def wait(self, loop):\n        loop.time()\n")
    assert found["Client.wait"].hits == {"loop.time"}


def test_module_scope_is_its_own_entry() -> None:
    found = _found("SQL = \"UPDATE drops SET deadline_at = now() + interval '5 s'\"\n")
    assert found["<module>"].hits == {"interval"}


def test_tests_meta_is_scanned(tmp_path: Path) -> None:
    meta = tmp_path / "tests" / "meta"
    meta.mkdir(parents=True)
    source = "import subprocess\ndef test_m():\n    subprocess.run(['x'], timeout=60)\n"
    (meta / "test_m.py").write_text(source)
    found = timing_scan.scan_tree(tmp_path)
    assert found["tests/meta/test_m.py::test_m"].hits == {"kw:timeout"}


# ---------------------------------------------------------------- who calls whom
def test_refs_follow_imports() -> None:
    found = _found(
        "from tests._wallet_wait import drop_probe as probe\n"
        "async def test_a(pay, drop):\n    async with probe(pay, drop):\n        pass\n"
    )
    assert "tests/_wallet_wait.py::drop_probe" in found["test_a"].refs


def test_refs_follow_module_imports() -> None:
    src = "from tests import _engine\nasync def test_a():\n    await _engine.wait_until(lambda: True)\n"
    found = _found(src, modules=("tests/_engine.py",))
    assert "tests/_engine.py::wait_until" in found["test_a"].refs


def test_refs_follow_same_module_and_self_calls() -> None:
    found = _found(
        "def helper():\n    pass\ndef test_a():\n    helper()\n"
        "class C:\n    def a(self):\n        self.b()\n    def b(self):\n        pass\n"
    )
    assert f"{REL}::helper" in found["test_a"].refs
    assert f"{REL}::C.b" in found["C.a"].refs


def test_a_script_is_found_by_its_file_name() -> None:
    found = _found(
        'from pathlib import Path\nCLIENT = Path(__file__).with_name("_some_client.py")\n'
        "def _flood(run):\n    run(CLIENT)\n",
        rel="tests/concurrency/test_flood.py",
        modules=("tests/concurrency/_some_client.py",),
    )
    assert "tests/concurrency/_some_client.py" in found["_flood"].refs


def test_a_script_is_found_by_its_dotted_name() -> None:
    src = 'def _spawn(run):\n    run(["python", "-m", "tests.concurrency._some_client"])\n'
    found = _found(src, rel="tests/concurrency/test_x.py", modules=("tests/concurrency/_some_client.py",))
    assert "tests/concurrency/_some_client.py" in found["_spawn"].refs


def test_a_parameter_shadows_a_module_function() -> None:
    found = _found("def flood():\n    pass\ndef check(flood):\n    flood.get('x')\ndef use():\n    flood()\n")
    assert f"{REL}::flood" not in found["check"].refs
    assert f"{REL}::flood" in found["use"].refs


# ---------------------------------------------------------------- the checks against the list
def _f(
    name: str, *, perf: bool = False, hits: tuple[str, ...] = ("clock:monotonic",), refs: tuple[str, ...] = ()
) -> Found:
    return Found(name, perf, frozenset(hits), frozenset(refs))


def _tree(*found: Found) -> dict[str, Found]:
    return {f.name: f for f in found}


def test_unlisted_and_stale_are_problems() -> None:
    found = _tree(_f("tests/a.py::test_timed"), _f("tests/a.py::test_perf", perf=True))
    listed = {"tests/a.py::test_gone": Timed("data", "a clock read used as a value")}
    problems = timing_scan.problems(found, listed)
    assert problems["unlisted"] == ["tests/a.py::test_timed"]
    assert problems["stale"] == ["tests/a.py::test_gone"]


@pytest.mark.parametrize(
    ("entry", "bad"),
    [
        (Timed("bound", "< 300 ms against 2 s", 300.0, 62.6), False),
        (Timed("guard", "a hang guard", 1000.0, 300.0), True),  # 3.3x
        (Timed("bound", "no numbers"), True),
        (Timed("race", "only a bound", 500.0), True),
        (Timed("data", "a value, but with numbers", 1.0, 0.1), True),
        (Timed("scaled", "the bound grows with the measured time"), False),
        (Timed("server", "the app's own lock timeout"), False),
        (Timed("server", "with numbers it doesn't have", 5000.0, 10.0), True),
    ],
)
def test_margins_are_at_least_4x(entry: Timed, bad: bool) -> None:
    found = _tree(_f("tests/a.py::test_a"))
    problems = timing_scan.problems(found, {"tests/a.py::test_a": entry})
    assert bool(problems["margin"]) is bad, problems


def test_callers_of_a_measuring_helper_are_timed() -> None:
    found = _tree(
        _f("tests/_h.py::probe"),
        _f("tests/a.py::test_listed", hits=(), refs=("tests/_h.py::probe",)),
        _f("tests/a.py::test_unlisted", hits=(), refs=("tests/_h.py::probe",)),
        _f("tests/a.py::test_perf", perf=True, hits=(), refs=("tests/_h.py::probe",)),
    )
    listed = {
        "tests/_h.py::probe": Timed("measures", "returns the waits"),
        "tests/a.py::test_listed": Timed("bound", "< 150 ms against 209-275 ms", 150.0, 20.0),
    }
    assert timing_scan.problems(found, listed)["measures"] == ["tests/a.py::test_unlisted"]


def test_a_method_helper_is_called_through_any_object() -> None:
    """Review M-e: `c.wait_closed()` on a local can't be typed; any call of that method name counts."""
    found = _found(
        "class LiveClient:\n    async def wait_closed(self):\n        pass\n"
        "async def test_a(c):\n    await c.wait_closed()\n"
    )
    assert "attr:wait_closed" in found["test_a"].refs
    tree = {f"{REL}::{name}": f for name, f in found.items()}
    listed = {f"{REL}::LiveClient.wait_closed": Timed("measures", "waits `within`")}
    assert timing_scan.problems(tree, listed)["measures"] == [f"{REL}::test_a"]


def test_a_measuring_helper_nothing_calls_is_a_problem() -> None:
    found = _tree(_f("tests/_h.py::probe"))
    listed = {"tests/_h.py::probe": Timed("measures", "returns the waits")}
    assert timing_scan.problems(found, listed)["measures"] == ["tests/_h.py::probe: nothing calls it"]


def test_a_measuring_helpers_listed_caller_isnt_stale() -> None:
    found = _tree(_f("tests/_h.py::probe"), _f("tests/a.py::test_a", hits=(), refs=("tests/_h.py::probe",)))
    listed = {
        "tests/_h.py::probe": Timed("measures", "returns the waits"),
        "tests/a.py::test_a": Timed("bound", "< 150 ms", 150.0, 20.0),
    }
    assert timing_scan.problems(found, listed)["stale"] == []


@pytest.mark.parametrize(
    ("callers", "bad"),
    [
        ((_f("tests/a.py::test_p", perf=True, hits=(), refs=("tests/_c.py",)),), False),
        (
            (
                _f("tests/a.py::_helper", hits=(), refs=("tests/_c.py::flood",)),
                _f("tests/a.py::test_p", perf=True, hits=(), refs=("tests/a.py::_helper",)),
            ),
            False,
        ),
        ((_f("tests/a.py::test_v", hits=(), refs=("tests/_c.py",)),), True),
        (
            (
                _f("tests/a.py::_helper", hits=(), refs=("tests/_c.py::flood",)),
                _f("tests/a.py::test_v", hits=(), refs=("tests/a.py::_helper",)),
            ),
            True,
        ),
        ((), True),  # nothing calls it: can't be shown to be perf-only
    ],
)
def test_perf_only_helpers_are_reached_from_perf_tests_only(callers: tuple[Found, ...], bad: bool) -> None:
    found = _tree(_f("tests/_c.py::flood"), *callers)
    listed = {"tests/_c.py::flood": Timed("perf-only", "the flood client")}
    assert bool(timing_scan.problems(found, listed)["perf-only"]) is bad


# ---------------------------------------------------------------- measured margins (`--measured`)
def test_a_site_belongs_to_the_function_it_is_in(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_m.py").write_text(
        "X = 1\n\nasync def test_a():\n    pass\n\nclass C:\n    async def wait(self):\n        pass\n"
    )
    assert timing_scan.owner(tmp_path, "tests/test_m.py:4") == "tests/test_m.py::test_a"
    assert timing_scan.owner(tmp_path, "tests/test_m.py:8") == "tests/test_m.py::C.wait"
    assert timing_scan.owner(tmp_path, "tests/test_m.py:1") == "tests/test_m.py::<module>"


def test_the_site_with_least_room_decides_and_under_4x_is_named(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_m.py").write_text("async def test_a():\n    pass\n    pass\n")

    def site(bound_s: float, elapsed_s: float) -> dict[str, object]:
        return {"tightest": {"bound_s": bound_s, "elapsed_s": elapsed_s, "ratio": elapsed_s / bound_s}}

    data = {"waits": {"tests/test_m.py:2": site(5.0, 0.5)}, "bids": {"tests/test_m.py:3": site(2.0, 0.6)}}
    now = timing_scan.measured(tmp_path, data)
    assert now == {"tests/test_m.py::test_a": (2000.0, 600.0)}  # 3.3x beats 10x
    listed = {"tests/test_m.py::test_a": Timed("race", "a 2 s deadline", 2000.0, 100.0)}
    assert timing_scan.measured_problems(listed, now) == [
        "tests/test_m.py::test_a: measured 2000 / 600.0 ms = 3.3x"
    ]


def test_a_site_with_a_qualified_name_needs_no_line(tmp_path: Path) -> None:
    """Review L-b: the plugin names the function, so moved lines don't misattribute old numbers."""
    assert timing_scan.owner(tmp_path, "tests/m.py:9:test_a.<locals>.burst") == "tests/m.py::test_a"
    assert timing_scan.owner(tmp_path, "tests/m.py:9:Client.wait") == "tests/m.py::Client.wait"


def test_an_entry_the_plugin_doesnt_apply_to_is_not_named() -> None:
    now = {"tests/m.py::test_a": (1000.0, 995.0)}  # a bid sent near its deadline on purpose
    listed = {"tests/m.py::test_a": Timed("race", "measured by hand", 1000.0, 160.0, plugin=False)}
    assert timing_scan.measured_problems(listed, now) == []
