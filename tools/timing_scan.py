"""B13a (M1): every clock read and every deadline in the tests, so `make verify` keeps none it hasn't listed.

B13's scan saw only direct `time.monotonic()` / `time.perf_counter()` calls. This one reads each file's `ast`
and records, per top-level function or method (nested functions and lambdas belong to the one they're in; a
module's own statements are `<module>`):

- **clock reads:** `time.{time, monotonic, perf_counter, process_time, thread_time, clock_gettime}` and their
  `_ns` variants, however `time` or the function was imported; any zero-argument `.time()` on something that
  isn't the `time` module (`loop.time()`); `datetime.now()`, `.utcnow()`, `date.today()`.
- **deadlines:** calls named `wait_for`, `timeout`, `timeout_at`; `.wait(n)`; any `timeout=`, `*_timeout=`,
  `*_timeout_s=`, `within=` or `deadline=` argument; SQL `interval '<n> ms|s'` (minutes and longer are far
  enough not to race a test step); `timedelta(milliseconds=…|seconds=…)` given as a `*_in` / `*_ago` /
  `deadline*` argument or used in a comparison.
- **refs:** what the function refers to, so the callers of a helper can be found: functions by import or by
  name, `self.method`, and a script by its file name in a string (directly or through a module constant).

Not counted (B13a D2 = A): `asyncio.sleep`, sleep-paced polls, and bounds on the server side.

The checks against `tests/meta/timed_in_verify.py` are `problems()`. A margin is `bound_ms / seen_ms`, the
bound against the worst seen under a loaded `make verify`; it must be at least 4 (B13's rule).

    python -m tools.timing_scan             # what is timed outside `perf`, and what the list gets wrong
    python -m tools.timing_scan --measured  # after `DROP_MEASURE_DEADLINES=1 make verify`: each margin now
"""

from __future__ import annotations

import ast
import itertools
import json
import re
import sys
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Final, Literal

CLOCKS: Final = frozenset(
    {
        name + suffix
        for name in ("time", "monotonic", "perf_counter", "process_time", "thread_time", "clock_gettime")
        for suffix in ("", "_ns")
    }
)
DEADLINE_CALLS: Final = frozenset(
    {"wait_for", "timeout", "timeout_at", "fail_after", "move_on_after", "settimeout"}
)
NOW_CALLS: Final = frozenset({"now", "utcnow", "today"})
DEADLINE_KEYWORDS: Final = re.compile(  # B18: `within_s=`, `within_ms=` (not `deadline_ms`: an epoch)
    r"^(timeout|deadline)$|^within(_s|_ms)?$|_timeout(_s|_ms)?$|^timeout_(s|ms)$"
)
TIMEDELTA_KEYWORDS: Final = re.compile(r"_in$|_ago$|^deadline")
_SHORT: Final = r"'[^']*?\b\d+(\.\d+)?\s*(ms|msecs?|milliseconds?|s|secs?|seconds?)\b[^']*'"
INTERVAL: Final = re.compile(  # `interval '700 ms'`, `'700 ms'::interval`, `make_interval(secs => …)`
    rf"interval\s+{_SHORT}|{_SHORT}\s*::\s*interval|make_interval\s*\(", re.IGNORECASE
)
MARGIN: Final = 4.0
MAIN: Final = re.compile(r"""^if __name__ == ["']__main__["']:""", re.MULTILINE)
MODULE: Final = "<module>"

Kind = Literal["bound", "guard", "race", "scaled", "data", "server", "measures", "perf-only"]
WITH_NUMBERS: Final = frozenset({"bound", "guard", "race"})


@dataclass(frozen=True, slots=True)
class Found:
    name: str  # "tests/x.py::test_a", "tests/x.py::Client.wait", "tests/x.py::<module>"
    perf: bool
    hits: frozenset[str]  # "clock:monotonic", "loop.time", "now", "deadline:wait_for", "kw:timeout", …
    refs: frozenset[str]  # "tests/_h.py::probe" (a function) or "tests/c/_client.py" (a script)


@dataclass(frozen=True, slots=True)
class Timed:
    """One entry of the list: what the timing in a function proves, and its margin where it has one.

    - `bound`: time is a proxy for a property (`< 300 ms` against the 2 s it rules out).
    - `guard`: a timeout that only stops a hang.
    - `race`: a deadline the test's outcome races.
    - `scaled`: the bound is computed from a measured time, so slowness can only lower what it counts.
    - `data`: a clock read used as a value (a token's `exp`, an offset); nothing is bounded.
    - `server`: a timeout the app itself applies, given as production gives it (a lock timeout, an adapter's
      HTTP timeout): a server-side bound, which B13a (D2 = A) leaves to B13b.
    - `measures`: a helper that returns a measurement; each caller outside `perf` must be listed itself.
    - `perf-only`: reached from `perf` tests only (a load client run as a process, a perf test's helper).

    `bound_ms` and `seen_ms` (the worst seen under a loaded `make verify`) belong to the first three only.
    """

    kind: Kind
    why: str
    bound_ms: float | None = None
    seen_ms: float | None = None
    plugin: bool = (
        True  # False: the measuring plugin's numbers don't apply (a bid sent near its deadline on purpose)
    )

    @property
    def margin(self) -> float | None:
        if self.bound_ms is None or not self.seen_ms:
            return None
        return self.bound_ms / self.seen_ms


# ---------------------------------------------------------------- one file
def _module_of(rel: str) -> str:
    return rel.removesuffix(".py").replace("/", ".")


def _rel_of(module: str) -> str:
    return module.replace(".", "/") + ".py"


# The marks that keep a test out of `make verify`: `perf` (B13), `load` and `chaos` (B12, plan D3). The list
# below is of what verify runs, so a test with one of them needs no entry.
OFF_VERIFY_MARKS: Final = frozenset({"perf", "load", "chaos"})
# Folders `make verify` never runs, left out of the scan: `tests/smoke/` skips without DROP_SMOKE=1; each
# test in `tests/load/` and `tests/chaos/` is `load` or `chaos` (tests/meta/test_b13_gate.py checks both),
# and their helpers are imported by those tests and fixtures only.
NOT_IN_VERIFY: Final = ("tests/smoke/", "tests/load/", "tests/chaos/")


def _is_perf_mark(node: ast.AST) -> bool:
    """The expression *is* `pytest.mark.perf` or `mark.perf` (or `load`, `chaos`), called or not: never
    `perf_db`, and never such a mark inside something else (`pytest.param(..., marks=…)`, an `if … else`),
    which marks only part of it."""
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute) and node.attr in OFF_VERIFY_MARKS:
        owner = node.value
        return (isinstance(owner, ast.Attribute) and owner.attr == "mark") or (
            isinstance(owner, ast.Name) and owner.id == "mark"
        )
    return False


def _marks_perf(value: ast.AST) -> bool:
    """A `pytestmark` value: the perf mark, or a list or tuple with it among its items."""
    items = value.elts if isinstance(value, ast.List | ast.Tuple) else [value]
    return any(_is_perf_mark(item) for item in items)


def _pytestmark_is_perf(body: list[ast.stmt]) -> bool:
    for stmt in body:
        targets: list[ast.expr] = []
        if isinstance(stmt, ast.Assign):
            targets = stmt.targets
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            targets = [stmt.target]
        value = stmt.value if isinstance(stmt, ast.Assign | ast.AnnAssign) else None
        is_mark = any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in targets)
        if value is not None and is_mark and _marks_perf(value):
            return True
    return False


@dataclass
class _Names:
    """What a module's imports and top-level names mean."""

    time_modules: set[str]
    time_functions: dict[str, str]  # local name → the `time` function it is
    datetime_names: set[str]  # names that are `datetime`, `date` (classes) or the `datetime` module
    imported: dict[str, str]  # local name → "path::function"
    modules: dict[str, str]  # local name → "path" of a module of ours
    functions: set[str]  # top-level function and class names defined here
    constants: dict[str, frozenset[str]]  # module-level name → refs of its value
    docstrings: set[int]  # ids of bare string statements: prose, never a deadline or a reference
    deadline_aliases: dict[str, str]  # `from asyncio import wait_for as wf`: local name → the deadline call


def _resolve_from(rel: str, node: ast.ImportFrom) -> str:
    if not node.level:
        return node.module or ""
    package = PurePosixPath(rel).parent.parts
    base = package[: len(package) - (node.level - 1)] if node.level > 1 else package
    return ".".join([*base, *([node.module] if node.module else [])])


def _names(rel: str, tree: ast.Module, modules: Collection[str]) -> _Names:
    names = _Names(set(), {}, set(), {}, {}, set(), {}, set(), {})
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant | ast.JoinedStr):
            names.docstrings.add(id(node.value))
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".")[0]
                if alias.name == "time":
                    names.time_modules.add(local)
                elif alias.name == "datetime":
                    names.datetime_names.add(local)
                elif alias.asname and _rel_of(alias.name) in modules:
                    names.modules[local] = _rel_of(alias.name)
        elif isinstance(node, ast.ImportFrom):
            source = _resolve_from(rel, node)
            for alias in node.names:
                local = alias.asname or alias.name
                if source == "time" and alias.name in CLOCKS:
                    names.time_functions[local] = alias.name
                elif source in ("asyncio", "anyio") and alias.name in DEADLINE_CALLS:
                    names.deadline_aliases[local] = alias.name
                elif source == "datetime" and alias.name in ("datetime", "date"):
                    names.datetime_names.add(local)
                elif _rel_of(f"{source}.{alias.name}") in modules:
                    names.modules[local] = _rel_of(f"{source}.{alias.name}")
                elif source.startswith(("tests", "tools", "app")):
                    names.imported[local] = f"{_rel_of(source)}::{alias.name}"
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.functions.add(stmt.name)
    return names


def _script_refs(value: str, scripts: Collection[str]) -> set[str]:
    """A script of ours (a file with a `__main__` guard) named by its file name in a string."""
    return {path for path in scripts if PurePosixPath(path).name in value}


def _dotted_script_refs(node: ast.AST, scripts: Collection[str]) -> set[str]:
    """A script run as a module: `"-m", "tests.concurrency._client"` among a call's arguments or in a list."""
    items = (
        node.elts
        if isinstance(node, ast.List | ast.Tuple)
        else node.args
        if isinstance(node, ast.Call)
        else []
    )
    found: set[str] = set()
    for flag, name in itertools.pairwise(items):
        if isinstance(flag, ast.Constant) and flag.value == "-m" and isinstance(name, ast.Constant):
            found |= {path for path in scripts if _module_of(path) == name.value}
    return found


def _locals(nodes: list[ast.AST]) -> set[str]:
    """Parameters and assigned names: a local `flood` is not the module's `flood()`."""
    return {n.arg for n in nodes if isinstance(n, ast.arg)} | {
        n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
    }


def _refs(
    nodes: list[ast.AST],
    rel: str,
    names: _Names,
    cls: str | None,
    scripts: Collection[str],
    local: set[str] | frozenset[str] = frozenset(),
) -> set[str]:
    refs: set[str] = set()
    called = {id(n.func) for n in nodes if isinstance(n, ast.Call)}
    for node in nodes:
        refs |= _dotted_script_refs(node, scripts)
        if id(node) in called and isinstance(node, ast.Attribute):
            receiver = node.value
            ours = isinstance(receiver, ast.Name) and (
                receiver.id in names.modules or receiver.id in ("self", "cls")
            )
            if not ours:  # `c.wait_closed()`: a method of an object; `_calls` matches it to a listed method
                refs.add(f"attr:{node.attr}")
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id not in local:
            if node.id in names.imported:
                refs.add(names.imported[node.id])
            elif node.id in names.functions:
                refs.add(f"{rel}::{node.id}")
            if node.id in names.constants:
                refs |= names.constants[node.id]
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id in names.modules:
                refs.add(f"{names.modules[node.value.id]}::{node.attr}")
            elif node.value.id in ("self", "cls") and cls is not None:
                refs.add(f"{rel}::{cls}.{node.attr}")
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in names.docstrings
        ):
            refs |= _script_refs(node.value, scripts)
    return refs


def _call_name(call: ast.Call) -> str:
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return call.func.id if isinstance(call.func, ast.Name) else ""


def _is_short_timedelta(node: ast.AST) -> bool:
    return any(
        isinstance(sub, ast.Call)
        and _call_name(sub) == "timedelta"
        and any(k.arg in ("milliseconds", "seconds", "microseconds") for k in sub.keywords)
        for sub in ast.walk(node)
    )


def _is_datetime(node: ast.expr, names: _Names) -> bool:
    if isinstance(node, ast.Name):
        return node.id in names.datetime_names
    return isinstance(node, ast.Attribute) and node.attr in ("datetime", "date")


def _strings(node: ast.AST) -> Iterator[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.JoinedStr):
        yield "".join(
            v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)
        )


def _hits(nodes: list[ast.AST], names: _Names) -> set[str]:
    hits: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id in names.time_modules and node.attr in CLOCKS:
                hits.add(f"clock:{node.attr}")
        elif (
            isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in names.time_functions
        ):
            hits.add(f"clock:{names.time_functions[node.id]}")
        if isinstance(node, ast.Call):
            name = _call_name(node)
            func = node.func
            if (
                name == "time"
                and isinstance(func, ast.Attribute)
                and not node.args
                and not node.keywords
                and not (isinstance(func.value, ast.Name) and func.value.id in names.time_modules)
            ):
                hits.add("loop.time")
            if name in NOW_CALLS and isinstance(func, ast.Attribute) and _is_datetime(func.value, names):
                hits.add("now")
            if name in DEADLINE_CALLS:
                hits.add(f"deadline:{name}")
            elif isinstance(func, ast.Name) and func.id in names.deadline_aliases:
                hits.add(f"deadline:{names.deadline_aliases[func.id]}")
            if (
                name == "wait"
                and isinstance(func, ast.Attribute)  # `proc.wait(5)`; a bare `wait(0.06)` is a test's sleep
                and len(node.args) == 1  # `proc.wait(TIMEOUT)` too; `asyncio.wait(tasks)` waits for tasks
                and not (isinstance(func.value, ast.Name) and func.value.id == "asyncio")
            ):
                hits.add("deadline:wait")
            for keyword in node.keywords:
                value = keyword.value
                no_deadline = isinstance(value, ast.Constant) and (
                    value.value is None or isinstance(value.value, str)
                )
                if keyword.arg and DEADLINE_KEYWORDS.search(keyword.arg) and not no_deadline:
                    hits.add(f"kw:{keyword.arg}")
                if (
                    keyword.arg
                    and TIMEDELTA_KEYWORDS.search(keyword.arg)
                    and _is_short_timedelta(keyword.value)
                ):
                    hits.add("timedelta")
        if isinstance(node, ast.Compare) and _is_short_timedelta(node):
            hits.add("timedelta")
        if id(node) not in names.docstrings and any(INTERVAL.search(text) for text in _strings(node)):
            hits.add("interval")
    return hits


def _inside(node: ast.AST) -> list[ast.AST]:
    """Every node in `node`'s body, nested functions and lambdas included."""
    return [sub for sub in ast.walk(node) if sub is not node]


def _module_level(tree: ast.Module) -> list[ast.AST]:
    """The module's own statements and a class's non-method ones (a function's decorators are its own)."""
    nodes: list[ast.AST] = []
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if isinstance(stmt, ast.ClassDef):
            for inner in stmt.body:
                if not isinstance(inner, ast.FunctionDef | ast.AsyncFunctionDef):
                    nodes.extend(ast.walk(inner))
        else:
            nodes.extend(ast.walk(stmt))
    return nodes


def scan_source(
    rel: str, source: str, modules: Collection[str] = (), scripts: Collection[str] | None = None
) -> dict[str, Found]:
    """Every function, method and the module scope of one file, timed or not (callers need the untimed).
    `modules`: our modules' paths, for imports; `scripts`: those run as processes (default: all of them)."""
    tree = ast.parse(source)
    names = _names(rel, tree, modules)
    scripts = modules if scripts is None else scripts
    for stmt in tree.body:  # module constants carry their refs to the functions that use them
        if isinstance(stmt, ast.Assign | ast.AnnAssign) and stmt.value is not None:
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            refs = frozenset(_refs(list(ast.walk(stmt.value)), rel, names, None, scripts))
            for target in targets:
                if isinstance(target, ast.Name) and refs:
                    names.constants[target.id] = refs
    module_perf = _pytestmark_is_perf(tree.body)
    found: dict[str, Found] = {}

    def add(name: str, nodes: list[ast.AST], perf: bool, cls: str | None) -> None:
        found[f"{rel}::{name}"] = Found(
            f"{rel}::{name}",
            perf,
            frozenset(_hits(nodes, names)),
            frozenset(_refs(nodes, rel, names, cls, scripts, set() if name == MODULE else _locals(nodes))),
        )

    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
            perf = module_perf or any(_is_perf_mark(d) for d in stmt.decorator_list)
            add(stmt.name, _inside(stmt), perf, None)
        elif isinstance(stmt, ast.ClassDef):
            class_perf = (
                module_perf
                or any(_is_perf_mark(d) for d in stmt.decorator_list)
                or _pytestmark_is_perf(stmt.body)
            )
            for inner in stmt.body:
                if isinstance(inner, ast.FunctionDef | ast.AsyncFunctionDef):
                    perf = class_perf or any(_is_perf_mark(d) for d in inner.decorator_list)
                    add(f"{stmt.name}.{inner.name}", _inside(inner), perf, stmt.name)
    add(MODULE, _module_level(tree), module_perf, None)
    return found


def scan_tree(root: Path) -> dict[str, Found]:
    """Every `.py` file under `root/tests`, `tests/meta` included."""
    files = sorted((root / "tests").rglob("*.py"))
    sources = {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8") for path in files}
    scripts = frozenset(rel for rel, text in sources.items() if MAIN.search(text))
    found: dict[str, Found] = {}
    for rel, text in sources.items():
        found.update(scan_source(rel, text, frozenset(sources), scripts))
    return found


# ---------------------------------------------------------------- against the list
def _calls(f: Found, helper: str) -> bool:
    """`f` calls `helper` directly: by name or import, or, for a method (`Class.method`), any `x.method(…)`
    (an object's type isn't known statically, so every call of that method name counts)."""
    function = helper.split("::", 1)[1]
    return helper in f.refs or ("." in function and f"attr:{function.rsplit('.', 1)[1]}" in f.refs)


def _callers(found: Mapping[str, Found], name: str) -> set[str]:
    """Functions calling `name` (`_calls`), or running its file as a script; a module's scope only passes refs
    on (through its constants)."""
    path = name.split("::", 1)[0]
    return {
        other
        for other, f in found.items()
        if other != name and not other.endswith(f"::{MODULE}") and (_calls(f, name) or path in f.refs)
    }


def _is_test(name: str) -> bool:
    return name.split("::", 1)[1].split(".")[-1].startswith("test")


def timed(found: Mapping[str, Found], listed: Mapping[str, Timed]) -> set[str]:
    """Outside `perf` with a clock read or a deadline, or calling a listed `measures` helper."""
    out = {name for name, f in found.items() if f.hits and not f.perf}
    for helper, entry in listed.items():
        if entry.kind == "measures" and helper in found:
            out |= {c for c in _callers(found, helper) if not found[c].perf and _calls(found[c], helper)}
    return out


def _perf_only_problems(found: Mapping[str, Found], helper: str) -> list[str]:
    """Walk up the callers until each path ends in a `perf` function; any other end is a problem."""
    problems: list[str] = []
    seen = {helper}
    todo = [helper]
    while todo:
        name = todo.pop()
        callers = _callers(found, name) - seen
        if not callers and name == helper:
            problems.append(f"{helper}: nothing calls it")
        for caller in sorted(callers):
            seen.add(caller)
            if found[caller].perf:
                continue
            if _is_test(caller):
                problems.append(f"{helper}: reached from {caller}")
            elif not _callers(found, caller) - seen:
                problems.append(f"{helper}: reached from {caller}, which nothing in perf calls")
            else:
                todo.append(caller)
    return problems


def problems(found: Mapping[str, Found], listed: Mapping[str, Timed]) -> dict[str, list[str]]:
    times = timed(found, listed)
    out: dict[str, list[str]] = {"unlisted": [], "stale": [], "margin": [], "measures": [], "perf-only": []}
    out["unlisted"] = sorted(times - set(listed))
    for name, entry in sorted(listed.items()):
        needed = name in times or (entry.kind == "perf-only" and name in found)
        if not needed:
            out["stale"].append(name)
        if entry.kind in WITH_NUMBERS:
            margin = entry.margin
            if margin is None or margin < MARGIN:
                out["margin"].append(f"{name}: {entry.bound_ms} / {entry.seen_ms} ms (need {MARGIN:g}x)")
        elif entry.bound_ms is not None or entry.seen_ms is not None:
            out["margin"].append(f"{name}: a {entry.kind} entry carries no numbers")
        if entry.kind == "measures" and name in found:
            callers = {c for c in _callers(found, name) if _calls(found[c], name)}
            if not callers:  # its callers can't be checked if none is found
                out["measures"].append(f"{name}: nothing calls it")
            out["measures"].extend(sorted({c for c in callers if not found[c].perf} - set(listed)))
        if entry.kind == "perf-only" and name in found:
            out["perf-only"].extend(_perf_only_problems(found, name))
    return out


# ---------------------------------------------------------------- measured margins
def owner(root: Path, site: str) -> str:
    """The listed name of the function a call site is in: by its qualified name
    ("tests/x.py:123:test_a.<locals>.burst" → `tests/x.py::test_a`), or for an older file ("tests/x.py:123")
    by the line as the file is now."""
    parts = site.split(":")
    if len(parts) == 3:
        rel, _, qualname = parts
        top = qualname.split(".<locals>.", 1)[0]
        return f"{rel}::{MODULE if top == '<module>' else top}"
    rel, _, line = site.rpartition(":")
    tree = ast.parse((root / rel).read_text(encoding="utf-8"))
    at = int(line)
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef) and stmt.lineno <= at <= (
            stmt.end_lineno or 0
        ):
            return f"{rel}::{stmt.name}"
        if isinstance(stmt, ast.ClassDef):
            for inner in stmt.body:
                inside = inner.lineno <= at <= (inner.end_lineno or 0)
                if isinstance(inner, ast.FunctionDef | ast.AsyncFunctionDef) and inside:
                    return f"{rel}::{stmt.name}.{inner.name}"
    return f"{rel}::{MODULE}"


def measured(root: Path, deadlines: Mapping[str, Any]) -> dict[str, tuple[float, float]]:
    """Per function, (bound_ms, seen_ms) of its call site with the least room, from `tests/_deadlines.py`'s
    `build/deadlines.json` (waits and bid races alike)."""
    out: dict[str, tuple[float, float]] = {}
    for table in (deadlines.get("waits", {}), deadlines.get("bids", {})):
        for site, entry in table.items():
            tight = entry["tightest"]
            name = owner(root, site)
            bound, seen = tight["bound_s"] * 1000, tight["elapsed_s"] * 1000
            old = out.get(name)
            if old is None or seen / bound > old[1] / old[0]:
                out[name] = (bound, seen)
    return out


def measured_problems(listed: Mapping[str, Timed], now: Mapping[str, tuple[float, float]]) -> list[str]:
    """Listed entries whose measured margin is under 4x, now."""
    bad = []
    for name, (bound, seen) in sorted(now.items()):
        entry = listed.get(name)
        if (
            entry is not None
            and entry.kind in WITH_NUMBERS
            and entry.plugin
            and seen > 0
            and bound / seen < MARGIN
        ):
            bad.append(f"{name}: measured {bound:.0f} / {seen:.1f} ms = {bound / seen:.1f}x")
    return bad


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    from tests.meta.timed_in_verify import TIMED  # the list is test code: imported only when run

    if args[:1] == ["--measured"]:  # after `DROP_MEASURE_DEADLINES=1 make verify`
        path = Path(args[1]) if len(args) > 1 else root / "build" / "deadlines.json"
        now = measured(root, json.loads(path.read_text(encoding="utf-8")))
        for name, (bound, seen) in sorted(now.items()):
            entry = TIMED.get(name)
            listed = f"listed {entry.bound_ms} / {entry.seen_ms}" if entry and entry.bound_ms else ""
            ratio = bound / seen if seen else float("inf")
            print(f"{ratio:>8.1f}x  {bound:>9.0f} / {seen:>8.1f} ms  {name}  {listed}")
        bad = measured_problems(TIMED, now)
        for item in bad:
            print(f"under {MARGIN:g}x: {item}")
        return 1 if bad else 0
    found = {name: f for name, f in scan_tree(root).items() if not name.startswith(NOT_IN_VERIFY)}
    for name in sorted(timed(found, TIMED)):
        entry = TIMED.get(name)
        margin = f"{entry.margin:.1f}x" if entry and entry.margin else ""
        label = entry.kind if entry else "UNLISTED"
        print(f"{label:<10} {margin:>7}  {name}  {','.join(sorted(found[name].hits))}")
    problems_ = problems(found, TIMED)
    for kind, items in problems_.items():
        for item in items:
            print(f"{kind}: {item}")
    return 1 if any(problems_.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
