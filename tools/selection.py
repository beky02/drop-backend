"""`make gate` (B13b): the slow and perf tests a change reaches, and why.

The owner's rules (25 Nov 2026, B13b D1 and the fallback list; 26 Nov 2026, B13d D1–D5):

- **Every slow test** when the diff touches `tests/conftest.py`, `pyproject.toml`, `uv.lock`,
  `docker-compose*`, `migrations/env.py`, `alembic.ini` or a migration already on `main` (edited, deleted or
  renamed). A folder's own `conftest.py` selects that folder's slow tests.
- **A new migration** (added since the base) runs the migration tests and the slow tests of the code and the
  tests that name the tables it touches, with the tables their triggers guard (every slow test when none can
  be read), and every perf test when one is a table the bid transaction uses (`BID_TABLES`). Its tables are
  read from its SQL strings, never its prose: the name after `CREATE/ALTER/DROP TABLE`, `INSERT INTO`,
  `UPDATE`, `DELETE FROM`, `FROM`, `JOIN`, `ON`, `REFERENCES`, `TRUNCATE`, and an `op.*` helper's arguments,
  kept when a migration creates that table; a computed name (`ON {t}`) is the string constants its names
  resolve to in the file. The code that names a table: each `app/modules/<m>/` (as a changed file of `<m>`)
  or file outside the modules whose SQL names it, worked out each run. A trigger link: a touched table named
  in a trigger function's body adds the tables that function guards, and so does redefining or dropping the
  function. A test names a table in its own SQL or through a helper function it uses (the route rule's walk).
- **The import graph** (grimp), everything else in Python. A test counts for a changed file only if it imports
  it directly, or through another module's `interface.py` (the interface imports it, transitively, inside
  `app`). An `app/modules/<m>/` file counts as module `<m>`: a test that imports any file of `<m>` counts.
  The walk never goes through `app.entrypoints` or a test helper, so one app change doesn't select every test
  that builds the app through `tests/_api.py`. A changed test helper (`tests/**/_*.py`) or `tools/` file is
  test code: it counts for the tests that import it through other helpers too, and for the tests that ask
  for a fixture a `conftest.py` imports from it.
- **Routes** (what the graph can't see, criterion 2): a test that drives `<m>` only over HTTP names one of
  `<m>`'s routes. A changed `app/modules/<m>/` file selects the slow tests that name one of `<m>`'s routes,
  in their own source or in a helper they import.
- **Ground that isn't Python:** `contracts/` → `tests/contract`, `infra/deploy/` (nginx) → `tests/ingress`,
  `tools/` and `tests/meta/` → `tests/meta`; `infra/postgres/` is read by `tests/_db.py` and counts as it.
- **Perf** only when a changed Python file is on a perf path (CLAUDE.md, B13): the perf tests the same rules
  reach from those files, and for the HTTP stack (`app/entrypoints/api.py`, the middlewares) the perf tests
  that time an HTTP answer.

`select` is pure: the changed paths and a `Tree` (the graph, the collected tests, the sources) in, a
`Selection` out. `load_tree` and `changed_paths` read the repository.

    python -m tools.selection [--base main | --diff A..B] [--not-code PATH] [--extra TEST]
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import re
import subprocess  # nosec B404 - fixed commands of our own, never a shell
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

ROOT: Final = Path(__file__).resolve().parents[1]
PACKAGES: Final = ("app", "tests", "tools")
API_PREFIX: Final = "/v1"  # app.entrypoints.api.API_PREFIX (a unit test holds them together)
SLOW_MARKS: Final = "slow and not perf and not load and not chaos"

# The owner's short list: these run every slow test (B13d: a migration only when it is already on the base).
FULL: Final = (
    "tests/conftest.py",
    "pyproject.toml",
    "uv.lock",
    "docker-compose*",
    "migrations/env.py",
    "alembic.ini",
)
MIGRATIONS: Final = "migrations/versions/*.py"
# B13d: the slow tests every new migration runs: each table's grants by role, and (found by their source)
# every file that runs the migrations itself.
MIGRATION_TESTS: Final = ("tests/integration/test_db_roles.py",)
RUNS_MIGRATIONS: Final = re.compile(r"\balembic_config\b|^from alembic import", re.MULTILINE)
# B13d D2 (the owner, 26 Nov 2026): a migration touching one of these runs every perf test: the tables the
# timed paths use. The bid's and the join's transaction (CLAUDE.md rule 3's lock order, the bidder's handle,
# the idempotency answer, the outbox, the flags its triggers read), the engine close's (the drop lock holds
# its product FOR SHARE; its audit row), the gateway's session sweep, and the webhook's. A unit test holds
# every table the perf paths' code names to this or `NOT_TIMED` (review M1).
BID_TABLES: Final = frozenset(
    {
        "drops",
        "products",
        "registrations",
        "wallets",
        "spend_counters",
        "user_limits",
        "ledger_entries",
        "bids",
        "bid_attempts",
        "users",
        "idempotency_keys",
        "idempotency_claims",
        "outbox",
        "feature_flags",
        "awards",
        "audit_log",
        "auth_sessions",
        "webhook_messages",
        "payment_events",
        "topup_orders",
        "finance_cases",
        "settlement_items",
    }
)
NOT_TIMED: Final = {  # named by a perf path module's code, outside its timed paths
    "admin_idempotency_keys": "the admin routes' replay store (app/shared/idempotency.py)",
    "deployment": "read when a process starts (app/shared/db.py); its trigger on ledger_entries is a link",
    "refresh_tokens": "the auth refresh route (the gateway imports auth for its session sweep)",
    # B16: the phone login's own tables; no bid, join, engine or gateway transaction reads or writes them
    "otp_numbers": "the phone login's code rows (the auth module the gateway imports)",
    "otp_sends": "the phone login's SMS caps (the auth module the gateway imports)",
    "signup_tokens": "the phone login's sign-up tokens (the auth module the gateway imports)",
}
FOLDERS: Final = (  # (changed path glob, test folder)
    ("contracts/*", "tests/contract/"),
    ("infra/deploy/*", "tests/ingress/"),
    ("tools/*", "tests/meta/"),
    ("tests/meta/*", "tests/meta/"),
)
READERS: Final = (("infra/postgres/*", "tests/_db.py"),)  # data a module reads counts as that module

# CLAUDE.md "How to work" (B13, B13b): a change here runs `make perf AB=main` on the perf tests it reaches.
PERF_PATHS: Final = (
    "app/modules/bids/*",
    "app/modules/registrations/*",
    "app/entrypoints/engine.py",  # the engine
    "app/modules/lifecycle/*",  # what the engine runs: the close, the phases
    "app/entrypoints/gateway.py",
    "app/modules/live/*",
    "app/modules/topups/webhooks.py",  # the webhook
    "app/modules/topups/router.py",  # its route
)
HTTP_STACK: Final = (
    "app/entrypoints/api.py",  # RawPathGuard, SurfaceGuard, GuardedCORSMiddleware, ResponseHeadersMiddleware
    "app/shared/logging.py",  # RequestIdMiddleware
    "app/shared/ratelimit.py",  # the webhook's QueuedCap, the bid route's limit (a Redis round trip)
    "app/shared/json_body.py",  # JsonRoute: every route's body
)
HTTP_PERF: Final = (  # the perf tests that time an HTTP answer through that stack
    "tests/concurrency/test_bid_perf.py::test_bid_http_p95_reported",
    "tests/concurrency/test_b09d_flood.py::test_honest_bid_accepted_under_a_replay_flood",
    "tests/concurrency/test_b09d_flood.py::test_honest_bid_accepted_under_a_forged_flood",
    # concurrency-clock (B13b review, MAJOR 4): HTTP bids timed through the in-process app
    "tests/concurrency/test_bid_wallet_wait.py::test_colluding_busy_wallets_never_make_an_honest_bid_too_late",
    "tests/concurrency/test_bid_wallet_wait.py::test_final_second_bid_is_not_decided_by_anothers_wallet",
    "tests/concurrency/test_bid_wallet_wait.py::test_busy_wallet_is_503_records_nothing_and_the_key_works_after_tight",
)
# The HTTP stack file every process logs through: its perf tests and the engine's and the gateway's.
ALSO_PERF: Final = {
    "app/shared/logging.py": (
        "tests/concurrency/test_engine_close_latency.py",
        "tests/concurrency/test_gateway_fanout_load.py",
    ),
}
# A test starts these as processes (`python -m app.entrypoints.engine`, `uvicorn …gateway:app`):
# no import shows them, the name in its source does.
STARTED: Final = re.compile(r"\bapp\.entrypoints\.(api|engine|gateway|worker)\b")

_METHODS: Final = frozenset({"get", "post", "put", "patch", "delete"})


@dataclass(frozen=True, slots=True)
class Tree:
    """What `select` reads: the import graph of app, tests and tools; the slow tests by file; the perf ids;
    and the source of every Python file under `app/`, `tests/`, `tools/` and `migrations/` (routes, fixtures,
    SQL)."""

    imports: Mapping[str, frozenset[str]]  # module -> the modules it imports directly
    slow: Mapping[str, int]  # slow test file -> its number of slow tests
    perf: Sequence[str]  # perf node ids
    sources: Mapping[str, str]  # repo path -> source


@dataclass
class Selection:
    full: list[str] = field(default_factory=list)  # why every slow test runs
    migrations: dict[str, list[str]] = field(default_factory=dict)  # new migration -> its tables, links, code
    files: dict[str, list[str]] = field(default_factory=dict)  # slow test file -> why
    perf_paths: list[str] = field(default_factory=list)  # changed files on a perf path
    perf: dict[str, list[str]] = field(default_factory=dict)  # perf node id -> why
    nothing: list[str] = field(default_factory=list)  # changed paths that select no slow test
    notes: list[str] = field(default_factory=list)

    def add(self, test: str, why: str) -> None:
        reasons = self.files.setdefault(test, [])
        if why not in reasons:
            reasons.append(why)


# ---------------------------------------------------------------- names
def module_of(path: str) -> str | None:
    """`app/x/y.py` -> `app.x.y`; a package's `__init__.py` -> the package; anything else -> None."""
    if not path.endswith(".py") or not path.startswith(tuple(f"{p}/" for p in PACKAGES)):
        return None
    name = path.removesuffix(".py").replace("/", ".")
    return name.removesuffix(".__init__")


def path_of(module: str, tree: Tree) -> str:
    for candidate in (module.replace(".", "/") + ".py", module.replace(".", "/") + "/__init__.py"):
        if candidate in tree.sources or candidate in tree.slow:
            return candidate
    return module.replace(".", "/") + ".py"


def app_module(name: str) -> str | None:
    """`app.modules.bids.service` -> `app.modules.bids` (CLAUDE.md's "module")."""
    parts = name.split(".")
    return ".".join(parts[:3]) if len(parts) >= 3 and parts[:2] == ["app", "modules"] else None


def is_interface(name: str) -> bool:
    return app_module(name) is not None and name.endswith(".interface")


def is_helper(name: str) -> bool:
    """Test code that isn't a test file or a conftest (`tests/_api.py`, `tests/x/_y.py`)."""
    last = name.rsplit(".", 1)[-1]
    return name.startswith("tests.") and last.startswith("_") and last != "__init__"


def _matches(path: str, globs: Iterable[str]) -> str | None:
    return next((g for g in globs if fnmatch.fnmatchcase(path, g)), None)


# ---------------------------------------------------------------- the graph
def _module_closure(interface: str, imports: Mapping[str, frozenset[str]]) -> set[str]:
    """What an `interface.py` reaches through modules: its module's files, the interfaces they import and
    those modules' files, and so on. A file outside `app/modules` (`app/shared`, `app/core`, an adapter) is
    reached when a module file imports it, and ends the walk there; `app.entrypoints` is never entered."""
    seen: set[str] = set()
    stack = [interface]
    while stack:
        current = stack.pop()
        if current != interface and app_module(current) is None:
            continue
        for name in imports.get(current, frozenset()):
            if name not in seen and name.startswith("app.") and not name.startswith("app.entrypoints"):
                seen.add(name)
                stack.append(name)
    return seen


def _helper_closure(start: str, imports: Mapping[str, frozenset[str]]) -> set[str]:
    """`start` and the test helpers it imports, transitively through helpers."""
    seen = {start}
    stack = [start]
    while stack:
        for name in imports.get(stack.pop(), frozenset()):
            if name not in seen and is_helper(name):
                seen.add(name)
                stack.append(name)
    return seen


def _test_files(tree: Tree) -> list[str]:
    """Every file with a slow or perf test."""
    return sorted({*tree.slow, *(node.split("::")[0] for node in tree.perf)})


def graph_reasons(changed: str, tree: Tree) -> dict[str, str]:
    """Test file -> why it counts for `changed` (a module name), by the import rules."""
    unit = app_module(changed)
    in_unit = (lambda n: app_module(n) == unit) if unit else (lambda n: n == changed)
    test_code = not changed.startswith("app.")
    found: dict[str, str] = {}
    for path in _test_files(tree):
        test = module_of(path)
        if test is None:
            continue
        direct = tree.imports.get(test, frozenset())
        hit = sorted(n for n in direct if in_unit(n))
        if hit:
            found[path] = f"imports {hit[0]}"
            continue
        via = sorted(
            i
            for i in direct
            if is_interface(i) and not in_unit(i) and any(map(in_unit, _module_closure(i, tree.imports)))
        )
        if via:
            found[path] = f"through {via[0]}"
            continue
        if test_code:
            helpers = sorted(
                h for h in _helper_closure(test, tree.imports) - {test} if changed in tree.imports.get(h, ())
            )
            if helpers:
                found[path] = f"through {helpers[0]}"
    if test_code:
        for path, name in fixture_users(changed, tree).items():
            found.setdefault(path, f"asks for fixture {name}")
    return found


# ---------------------------------------------------------------- fixtures a conftest imports
def _conftest_imports(source: str) -> dict[str, set[str]]:
    """Module -> the names a conftest imports from it (its fixtures, by pytest's rules)."""
    names: dict[str, set[str]] = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.setdefault(node.module, set()).update(alias.asname or alias.name for alias in node.names)
    return names


def _parameters(source: str) -> set[str]:
    """Every parameter name of every function in a file: the fixtures its tests and fixtures ask for."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            found.update(a.arg for a in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs])
    return found


def fixture_users(changed: str, tree: Tree) -> dict[str, str]:
    """Test file -> a fixture it asks for that a conftest in scope imports from `changed`."""
    found: dict[str, str] = {}
    for conftest, source in sorted(tree.sources.items()):
        if not conftest.endswith("conftest.py"):
            continue
        names = _conftest_imports(source).get(changed, set())
        if not names:
            continue
        scope = conftest.removesuffix("conftest.py")
        for path in _test_files(tree):
            if path.startswith(scope) and path in tree.sources:
                asked = sorted(names & _parameters(tree.sources[path]))
                if asked:
                    found[path] = f"{asked[0]} ({conftest})"
    return found


# ---------------------------------------------------------------- routes
def routes(source: str) -> list[str]:
    """The paths a router file serves, under `/v1`: `APIRouter(prefix=…)` and each `@router.<method>(…)`."""
    tree = ast.parse(source)
    prefixes: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            call = node.value
            if isinstance(call.func, ast.Name) and call.func.id == "APIRouter":
                prefix = next(
                    (
                        k.value.value
                        for k in call.keywords
                        if k.arg == "prefix" and isinstance(k.value, ast.Constant)
                    ),
                    "",
                )
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        prefixes[target.id] = str(prefix)
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for deco in node.decorator_list:
            if (
                isinstance(deco, ast.Call)
                and isinstance(deco.func, ast.Attribute)
                and deco.func.attr in _METHODS
                and isinstance(deco.func.value, ast.Name)
                and deco.func.value.id in prefixes
                and deco.args
                and isinstance(deco.args[0], ast.Constant)
            ):
                found.append(API_PREFIX + prefixes[deco.func.value.id] + str(deco.args[0].value))
    return found


def route_pattern(route: str) -> re.Pattern[str]:
    """A route as a test names it: each `{param}` is any one segment (a literal or an f-string field), and the
    path ends there (a quote, a query or a fragment), so `/v1/drops` doesn't match `/v1/drops/{id}`."""
    parts = re.split(r"\{[^}]*\}", route)
    body = r"[^/\"'\s?#]+".join(re.escape(part) for part in parts)
    return re.compile(body + r"(?=[\"'?#])")


def module_routes(unit: str, tree: Tree) -> list[str]:
    folder = unit.replace(".", "/") + "/"
    found: list[str] = []
    for path, source in sorted(tree.sources.items()):
        if path.startswith(folder) and path.endswith(".py"):
            found.extend(routes(source))
    return sorted(set(found))


Symbol = tuple[str, str]  # (helper module, a top-level name in it)


def _helper_imports(source: str) -> dict[str, Symbol]:
    """Local name -> the helper symbol it is, for every `from tests…_x import y [as z]` in a file."""
    found: dict[str, Symbol] = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module and is_helper(node.module):
            for alias in node.names:
                found[alias.asname or alias.name] = (node.module, alias.name)
    return found


def helper_symbols(module: str, source: str) -> dict[str, tuple[str, set[Symbol]]]:
    """A helper's top-level functions, classes and assignments: name -> (its source, the helper symbols it
    names: its own module's and those it imports from other helpers)."""
    parsed = ast.parse(source)
    top: dict[str, ast.stmt] = {}
    for node in parsed.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            top[node.name] = node
        elif isinstance(node, ast.Assign | ast.AnnAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    top[target.id] = node
    imported = _helper_imports(source)
    found: dict[str, tuple[str, set[Symbol]]] = {}
    for name, node in top.items():  # node: a def, class or assignment
        used = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
        refs = {(module, n) for n in used if n in top and n != name} | {
            imported[n] for n in used if n in imported
        }
        found[name] = (ast.get_source_segment(source, node) or "", refs)
    return found


def _first_route(source: str, patterns: Sequence[tuple[str, re.Pattern[str]]]) -> str | None:
    return next((route for route, pattern in patterns if pattern.search(source)), None)


def route_reasons(unit: str, tree: Tree) -> dict[str, str]:
    """Test file -> the route of `unit` it names: in its own source, or in a helper function or class it
    imports or asks for as a conftest's fixture (or one those name, through helpers)."""
    patterns = [(route, route_pattern(route)) for route in module_routes(unit, tree)]
    return naming_reasons(patterns, tree, "calls")


def naming_reasons(
    patterns: Sequence[tuple[str, re.Pattern[str]]],
    tree: Tree,
    verb: str,
    text: Callable[[str], str] = lambda source: source,
    own: Callable[[str], str] | None = None,
) -> dict[str, str]:
    """Test file -> `<verb> <the first pattern's name it matches>`: in its own `text`, or in that of a helper
    function or class it imports or asks for as a conftest's fixture (or one those name, through helpers). The
    route rule (B13b) and the table rule (B13d D5)."""
    if not patterns:
        return {}
    symbols: dict[Symbol, tuple[str, set[Symbol]]] = {}
    for path, source in tree.sources.items():
        if (module := module_of(path)) is not None and is_helper(module):
            for name, value in helper_symbols(module, source).items():
                symbols[(module, name)] = value
    fixtures = _conftest_fixtures(tree)
    own_text = own or text
    route_of = {symbol: _first_route(text(body), patterns) for symbol, (body, _) in symbols.items()}
    grew = True
    while grew:  # a symbol that names one that names the route names it too
        grew = False
        for symbol, (_, refs) in sorted(symbols.items()):
            if route_of[symbol] is None:
                via = next((route_of[ref] for ref in sorted(refs) if route_of.get(ref)), None)
                if via is not None:
                    route_of[symbol] = via
                    grew = True

    def reaches(symbol: Symbol) -> str | None:
        return route_of.get(symbol)

    found: dict[str, str] = {}
    for path in _test_files(tree):
        source = tree.sources.get(path, "")
        if route := _first_route(own_text(source), patterns):
            found[path] = f"{verb} {route}"
            continue
        asked = _parameters(source) if source else set()
        used = set(_helper_imports(source).values()) if source else set()
        used |= {symbol for scope, name, symbol in fixtures if path.startswith(scope) and name in asked}
        for symbol in sorted(used):
            if route := reaches(symbol):
                found[path] = f"{verb} {route} through {symbol[0]}.{symbol[1]}"
                break
    return found


def _conftest_fixtures(tree: Tree) -> list[tuple[str, str, Symbol]]:
    """(the folder a conftest serves, a name it imports from a helper, that helper symbol)."""
    found: list[tuple[str, str, Symbol]] = []
    for path, source in sorted(tree.sources.items()):
        if path.endswith("conftest.py"):
            for name, symbol in _helper_imports(source).items():
                found.append((path.removesuffix("conftest.py"), name, symbol))
    return found


# ---------------------------------------------------------------- tables (B13d)
_HOLE: Final = "\x00"  # a computed part of a string: `\x00<its index>\x00`
_NAME: Final = r'(?:public\.)?"?(?:[A-Za-z0-9_]|\x00\d+\x00)+"?'
# a list of names; an alias only before a comma (`FROM a x, b y`), so a keyword is never taken for one
_LIST: Final = rf"({_NAME}(?:(?:\s+(?:AS\s+)?[A-Za-z_]\w*)?\s*,\s*{_NAME})*)"
_AT_TABLE: Final = re.compile(  # where SQL names a table
    r"\b(?:CREATE\s+(?:UNLOGGED\s+)?TABLE(?:\s+IF\s+NOT\s+EXISTS)?|ALTER\s+TABLE(?:\s+IF\s+EXISTS)?"
    r"|DROP\s+TABLE(?:\s+IF\s+EXISTS)?|INSERT\s+INTO|MERGE\s+INTO|UPDATE|DELETE\s+FROM|TRUNCATE(?:\s+TABLE)?"
    r"|REFERENCES|FROM|JOIN|USING|ON(?:\s+TABLE)?|RENAME\s+TO|LOCK(?:\s+TABLE)?)\s+(?:ONLY\s+)?" + _LIST,
    re.IGNORECASE,
)
_CREATED: Final = re.compile(
    rf"\bCREATE\s+(?:UNLOGGED\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?({_NAME})"
    rf"|\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?{_NAME}\s+RENAME\s+TO\s+({_NAME})",
    re.IGNORECASE,
)
_FUNCTION: Final = re.compile(  # a function and its body (`$$ … $$` or `$tag$ … $tag$`)
    rf"\bCREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+({_NAME})\s*\(.*?\$(\w*)\$(.*?)\$\2\$",
    re.IGNORECASE | re.DOTALL,
)
_FUNCTION_CHANGED: Final = re.compile(
    rf"\b(?:CREATE(?:\s+OR\s+REPLACE)?|DROP|ALTER)\s+FUNCTION\s+(?:IF\s+EXISTS\s+)?({_NAME})",
    re.IGNORECASE,
)
_TRIGGER: Final = re.compile(  # a trigger's table and the function it runs
    rf"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?TRIGGER\s+.*?\bON\s+({_NAME})\s"
    rf".*?\bEXECUTE\s+(?:FUNCTION|PROCEDURE)\s+({_NAME})",
    re.IGNORECASE | re.DOTALL,
)
_GLOBAL: Final = re.compile(  # a statement that reaches past any one table: it can't be told (review M5, n1)
    r"(?:^|;|\b(?:BEGIN|THEN|ELSE|LOOP)\b|\$\w*\$)\s*((?:ALTER\s+(?:ROLE|USER|GROUP|DATABASE|SYSTEM|DEFAULT\s+PRIVILEGES|TYPE|DOMAIN|EXTENSION"
    r"|SCHEMA|SEQUENCE|POLICY|VIEW)|CREATE\s+(?:OR\s+REPLACE\s+)?(?:EXTENSION|TYPE|DOMAIN|ROLE|USER|GROUP"
    r"|SCHEMA|SEQUENCE|COLLATION|CAST|POLICY|RULE|VIEW|MATERIALIZED\s+VIEW)|DROP\s+(?:EXTENSION|TYPE|DOMAIN"
    r"|ROLE|USER|GROUP|SCHEMA|SEQUENCE|POLICY|RULE|VIEW|MATERIALIZED\s+VIEW)|(?:GRANT|REVOKE)\b[^;]*?\bON\s+"
    r"(?:SCHEMA|DATABASE|ALL\s+(?:TABLES|SEQUENCES|FUNCTIONS|ROUTINES)))\b)"
    r"|\b(EXECUTE\s+(?!FUNCTION\b|PROCEDURE\b|ON\b))",  # dynamic SQL in a DO block or a function
    re.IGNORECASE | re.MULTILINE,
)
_SQL: Final = re.compile(  # a statement, or an upper-case fragment (prose with a hole after "from" is not)
    r"^\s*\(?\s*(?:(?i:SELECT|INSERT|UPDATE|DELETE|WITH|CREATE|ALTER|DROP|TRUNCATE|GRANT|REVOKE|LOCK|MERGE"
    r"|COPY)|FROM|JOIN|INTO|USING|ON)\b"
)
_GRANT: Final = re.compile(r"^\s*(?:GRANT|REVOKE)\b", re.IGNORECASE)
_OP_SQL: Final = frozenset({"execute"})  # its SQL is a string, read with the others
_OP_NO_TABLE: Final = frozenset({"get_bind", "get_context", "f", "inline_literal", "run_async", "invoke"})
_OP_NEW_TABLE: Final = {"create_table": 0, "rename_table": 1}  # the argument that names a new table
_COPIES: Final = frozenset({"tuple", "list", "sorted", "set", "frozenset", "reversed"})
_HOLES: Final = re.compile(f"{_HOLE}(\\d+){_HOLE}")


@dataclass(frozen=True, slots=True)
class Strings:
    """A Python file's strings, read without running it: every string but the docstrings (a computed part
    marked as a hole), each hole's expression, what each name is bound to, and its `op.<helper>(…)` calls."""

    texts: list[str]
    holes: list[ast.expr]
    bindings: dict[str, list[ast.expr]]
    op_calls: list[tuple[str, list[ast.expr]]]


def _docstrings(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def strings(source: str) -> Strings:
    parsed = ast.parse(source)
    skip = _docstrings(parsed)
    out = Strings(texts=[], holes=[], bindings={}, op_calls=[])

    def hole(expr: ast.expr) -> str:
        out.holes.append(expr)
        return f"{_HOLE}{len(out.holes) - 1}{_HOLE}"

    def render(node: ast.AST) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            return "".join(
                str(v.value) if isinstance(v, ast.Constant) else hole(v.value)
                for v in node.values
                if isinstance(v, ast.Constant | ast.FormattedValue)
            )
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = render(node.left), render(node.right)
            if left is None and right is None:
                return None
            return (hole(node.left) if left is None else left) + (
                hole(node.right) if right is None else right
            )
        return None

    def bind(target: ast.expr, value: ast.expr) -> None:
        for name in ast.walk(target):
            if isinstance(name, ast.Name):
                out.bindings.setdefault(name.id, []).append(value)

    def visit(node: ast.AST) -> None:
        if id(node) in skip:
            return
        if isinstance(node, ast.Assign):
            for target in node.targets:
                bind(target, node.value)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            bind(node.target, node.value)
        elif isinstance(node, ast.For | ast.AsyncFor | ast.comprehension):
            bind(node.target, node.iter)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "op"
        ):
            out.op_calls.append((node.func.attr, [*node.args, *(k.value for k in node.keywords)]))
        if isinstance(node, ast.Constant | ast.JoinedStr | ast.BinOp):
            text = render(node)
            if text is not None:
                out.texts.append(text)
                return
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(parsed)
    return out


def _values(expr: ast.expr, found: Strings, seen: frozenset[str] = frozenset()) -> set[str] | None:
    """The strings `expr` can be, from the file alone; None when it can't be told (a parameter, an import, a
    call we don't know)."""
    match expr:
        case ast.Constant(value=str() as value):
            return {value}
        case ast.Constant():
            return set()
        case ast.Tuple(elts=items) | ast.List(elts=items) | ast.Set(elts=items):
            return _union([_values(item, found, seen) for item in items])
        case ast.Dict(keys=keys, values=values):
            return _union(
                [_values(k, found, seen) for k in keys if k is not None]
                + [_values(v, found, seen) for v in values]
            )
        case ast.Starred(value=inner) | ast.Subscript(value=inner):
            return _values(inner, found, seen)
        case ast.Name(id=name):
            if name in seen:
                return set()
            bound = found.bindings.get(name)
            if not bound:
                return None
            return _union([_values(value, found, seen | {name}) for value in bound])
        case ast.BinOp(left=left, right=right):
            return _union([_values(left, found, seen), _values(right, found, seen)])
        case ast.IfExp(body=body, orelse=orelse):
            return _union([_values(body, found, seen), _values(orelse, found, seen)])
        case ast.GeneratorExp(elt=elt) | ast.ListComp(elt=elt) | ast.SetComp(elt=elt):
            return _values(elt, found, seen)
        case ast.Call(func=ast.Attribute(attr="join"), args=[inner]):  # `", ".join(TABLES)`
            return _values(inner, found, seen)
        case ast.Call(func=ast.Attribute(attr="items" | "keys" | "values", value=inner), args=[]):
            return _values(inner, found, seen)
        case ast.Call(func=ast.Name(id=copy), args=[inner]) if copy in _COPIES:
            return _values(inner, found, seen)
    return None


def _union(parts: Sequence[set[str] | None]) -> set[str] | None:
    if any(part is None for part in parts):
        return None
    return set().union(*(part for part in parts if part is not None))


def _spellings(name: str, found: Strings) -> set[str] | None:
    """A name as SQL wrote it -> the names it can be (`public.` and quotes off, lower case); None when a hole
    in it can't be told."""
    name = name.strip('"')
    name = name[len("public.") :] if name.lower().startswith("public.") else name
    holes = _HOLES.findall(name)
    if not holes:
        return {name.lower()}
    if len(holes) > 1:
        return None
    values = _values(found.holes[int(holes[0])], found)
    if values is None:
        return None
    before, _, after = _HOLES.sub(_HOLE, name).partition(_HOLE)
    return {f"{before}{value}{after}".lower() for value in values}


def _shown(text: str) -> str:
    return " ".join(_HOLES.sub("{…}", text).split())[:60]


def _names_at(pattern: re.Pattern[str], text: str, found: Strings) -> tuple[set[str], list[str]]:
    """Every name `pattern`'s groups catch in `text` (a list's aliases dropped), and the ones that can't be
    told."""
    names: set[str] = set()
    unread: list[str] = []
    for match in pattern.finditer(text):
        for group in match.groups():
            for piece in re.split(r"\s*,\s*", group or ""):
                if not piece.split():
                    continue
                spelled = _spellings(piece.split()[0], found)
                if spelled is None:
                    unread.append(_shown(match.group(0)))
                else:
                    names |= spelled
    return names, unread


def _op_strings(args: Sequence[ast.expr], found: Strings) -> set[str]:
    """Every string an `op.*` helper's arguments hold or name (`sa.Column("x")`, a module constant), and the
    table of a dotted one (`sa.ForeignKey("users.id")`: review M3)."""
    out: set[str] = set()
    for arg in args:
        for node in ast.walk(arg):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                values = {node.value}
            elif isinstance(node, ast.Name):
                values = _values(node, found) or set()
            else:
                continue
            for value in values:
                value = value.lower().removeprefix("public.")
                out |= {value, value.split(".")[0]}
    return out


def _migration_sources(tree: Tree) -> dict[str, str]:
    return {
        path: source for path, source in sorted(tree.sources.items()) if fnmatch.fnmatchcase(path, MIGRATIONS)
    }


def known_tables(tree: Tree) -> set[str]:
    """Every table a migration in the tree creates (or renames to)."""
    known: set[str] = set()
    for source in _migration_sources(tree).values():
        found = strings(source)
        for text in found.texts:
            known |= _names_at(_CREATED, text, found)[0]
        for helper, args in found.op_calls:
            if (at := _OP_NEW_TABLE.get(helper)) is not None and len(args) > at:
                known |= {v.lower() for v in _values(args[at], found) or set()}
    return known


@dataclass(frozen=True, slots=True)
class TableRead:
    tables: frozenset[str]  # the known tables it touches
    functions: frozenset[str]  # the functions it creates, replaces, alters or drops
    unread: tuple[str, ...]  # what it names that can't be told


def migration_tables(source: str, known: set[str]) -> TableRead:
    """The tables a migration touches, from its SQL strings and its `op.*` helpers (not its prose). A
    statement past any one table (a role, a type, a schema's grants, dynamic SQL) can't be told."""
    found = strings(source)
    names: set[str] = set()
    unread: list[str] = []
    functions: set[str] = set()
    for text in found.texts:
        read, cannot = _names_at(_AT_TABLE, text, found)
        names |= read
        unread += cannot
        unread += [_shown(text[m.start(m.lastindex or 0) :]) for m in _GLOBAL.finditer(text)]
        changed, cannot = _names_at(_FUNCTION_CHANGED, text, found)
        functions |= changed
        unread += cannot
    for helper, args in found.op_calls:
        if helper in _OP_SQL or helper in _OP_NO_TABLE:
            continue
        hit = _op_strings(args, found) & known
        if not hit:
            unread.append(f"op.{helper}(…) names no table a migration creates")
        names |= hit
    return TableRead(frozenset(names & known), frozenset(functions), tuple(unread))


def trigger_links(tree: Tree) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """From every migration in the tree: (a table -> the tables whose functions read it, a function -> the
    tables whose DDL calls it: a trigger's `ON t`, a CHECK in `CREATE TABLE t`). One level: what a trigger's
    own writes fire isn't followed."""
    known = known_tables(tree)
    reads: dict[str, set[str]] = {}
    uses: dict[str, set[str]] = {}
    texts: list[tuple[str, Strings]] = []
    for source in _migration_sources(tree).values():
        found = strings(source)
        for text in found.texts:
            texts.append((text, found))
            for match in _FUNCTION.finditer(text):
                body = _names_at(_AT_TABLE, match.group(3), found)[0] & known
                for name in _spellings(match.group(1), found) or set():
                    reads.setdefault(name, set()).update(body)
    for text, found in texts:
        if _GRANT.match(text):
            continue
        defined = {n for m in _FUNCTION.finditer(text) for n in _spellings(m.group(1), found) or set()}
        named: set[str] | None = None
        for function in sorted(reads.keys() - defined):
            if re.search(rf"\b{re.escape(function)}\s*\(", text, re.IGNORECASE):
                named = _names_at(_AT_TABLE, text, found)[0] & known if named is None else named
                uses.setdefault(function, set()).update(named)
        for match in _TRIGGER.finditer(text):
            tables = _spellings(match.group(1), found) or set()
            for function in _spellings(match.group(2), found) or set():
                uses.setdefault(function, set()).update(tables & known)
    links: dict[str, set[str]] = {}
    for function, tables in reads.items():
        for table in tables:
            links.setdefault(table, set()).update(uses.get(function, set()) - {table})
    return links, uses


def code_owner(path: str) -> str:
    """`app/modules/<m>/x.py` -> `app/modules/<m>/` (the module); any other file is its own owner."""
    module = module_of(path)
    unit = app_module(module) if module else None
    return unit.replace(".", "/") + "/" if unit else path


def table_owners(tables: Iterable[str], tree: Tree) -> dict[str, set[str]]:
    """Owner (a module folder, or a file outside the modules: `app/shared/…`, `tools/dev_flags.py`) -> the
    tables its SQL names, worked out from the sources (B13d D1). A statement whose table it computes and can't
    tell counts as every table (prose with a hole doesn't: review M7)."""
    wanted = set(tables)
    owners: dict[str, set[str]] = {}
    for path, source in sorted(tree.sources.items()):
        if not (path.startswith(("app/", "tools/")) and path.endswith(".py")):
            continue
        found = strings(source)
        named: set[str] = set()
        for text in found.texts:
            read, unread = _names_at(_AT_TABLE, text, found)
            named |= wanted if unread and _SQL.match(text) else read & wanted
        if named:
            owners.setdefault(code_owner(path), set()).update(named)
    return owners


def importing_units(module: str, tree: Tree) -> set[str]:
    """The modules (`app.modules.<m>`) with a file that imports `module` directly."""
    return {
        unit
        for name, deps in tree.imports.items()
        if module in deps and (unit := app_module(name)) is not None
    }


def _tables_named(source: str, wanted: set[str], *, whole_file: bool) -> str:
    """The tables of `wanted` a test file's (or a helper symbol's) SQL names, one per line: computed names
    resolved from the file; in a whole file, a statement whose table it can't tell names every one."""
    try:
        found = strings(source)
    except SyntaxError:
        return ""
    named: set[str] = set()
    for text in found.texts:
        read, unread = _names_at(_AT_TABLE, text, found)
        named |= wanted if unread and whole_file and _SQL.match(text) else read & wanted
    return "\n".join(sorted(named))


def table_reasons(tables: Iterable[str], tree: Tree) -> dict[str, str]:
    """Test file -> a table it names in its SQL: its own, or a helper function's it uses (B13d D5)."""
    wanted = set(tables)
    patterns = [(table, re.compile(rf"^{re.escape(table)}$", re.MULTILINE)) for table in sorted(wanted)]
    return naming_reasons(
        patterns,
        tree,
        "names table",
        lambda source: _tables_named(source, wanted, whole_file=False),
        own=lambda source: _tables_named(source, wanted, whole_file=True),
    )


def migration_tests(tree: Tree) -> list[str]:
    """The slow test files every new migration runs: `MIGRATION_TESTS`, and every one that runs migrations."""
    return sorted(
        path
        for path in tree.slow
        if path in MIGRATION_TESTS or RUNS_MIGRATIONS.search(tree.sources.get(path, ""))
    )


# ---------------------------------------------------------------- the selection
def select(
    changed: Sequence[str],
    tree: Tree,
    *,
    added: Iterable[str] = (),
    not_code: Iterable[str] = (),
    extra: Iterable[str] = (),
) -> Selection:
    """`added`: the changed paths that don't exist at the base. A migration not in it is one already on the
    base (edited, deleted or renamed), so by default every changed migration runs every slow test."""
    out = Selection()
    skip = set(not_code)
    new = set(added)
    perf_whys: dict[str, list[str]] = {}
    for path in sorted(set(changed)):
        if path in skip:
            out.notes.append(f"{path}: counted as no code change (--not-code)")
            continue
        if _matches(path, FULL):
            out.full.append(f"{path}: shared ground (every slow test)")
            continue
        if fnmatch.fnmatchcase(path, MIGRATIONS):
            if path not in new:
                out.full.append(
                    f"{path}: a migration already on the base (edited, deleted or renamed): every slow test"
                )
                perf = _migration_perf(path, read_migration(path, tree), tree, out)
            else:
                perf = _select_migration(path, tree, out)
            for node, why in perf.items():
                perf_whys.setdefault(node, []).append(why)
            continue
        if fnmatch.fnmatchcase(path, "migrations/*.py"):  # what the migrations import (review m3)
            out.full.append(f"{path}: Python the migrations can import: every slow test")
            continue
        before = len(out.files)
        reached = _select_one(path, tree, out)
        if path.endswith(".py") and (_matches(path, PERF_PATHS) or path in HTTP_STACK):
            out.perf_paths.append(path)
            for node, why in perf_reasons(path, tree).items():
                perf_whys.setdefault(node, []).append(f"{path}: {why}")
        elif (module := module_of(path)) is not None and module.startswith("tests.") and not out.full:
            files = sorted({n.split("::")[0] for n in tree.perf})
            mine = [n for n in tree.perf if n.split("::")[0] == path]
            reach = [
                n
                for n in tree.perf
                if n.split("::")[0] in {f for f in files if module in perf_reach(f, tree)}
            ]
            if mine or reach:
                what = "a changed perf test file" if mine else "test code perf tests use"
                out.notes.append(
                    f"{path}: {what}, {len(mine or reach)} perf tests, not run (no perf path changed)"
                )
        if len(out.files) == before and not reached:
            out.nothing.append(path)
    for test in extra:
        out.add(test, "given (--extra)")
    out.perf = {node: sorted(set(whys)) for node, whys in sorted(perf_whys.items())}
    return out


def _closure(start: str, imports: Mapping[str, frozenset[str]]) -> set[str]:
    """Everything `start` imports, transitively, through anything (helpers and entrypoints too)."""
    seen = {start}
    stack = [start]
    while stack:
        for name in imports.get(stack.pop(), frozenset()):
            if name not in seen:
                seen.add(name)
                stack.append(name)
    return seen


def perf_reach(perf_file: str, tree: Tree) -> set[str]:
    """What a perf test file runs: its whole import closure, and the entrypoints its test code starts as
    processes (named in a source, `STARTED`) with theirs. Perf is few tests and costly to miss, so its walk
    has none of the slow tests' cuts."""
    module = module_of(perf_file)
    if module is None:
        return set()
    reach = _closure(module, tree.imports)
    started = {
        f"app.entrypoints.{m}"
        for name in reach
        if name.startswith("tests.")
        for m in STARTED.findall(tree.sources.get(path_of(name, tree), ""))
    }
    for entry in started - reach:
        reach |= _closure(entry, tree.imports)
    return reach


def perf_reasons(path: str, tree: Tree) -> dict[str, str]:
    """Perf node id -> why, for a changed file on a perf path. The HTTP stack: the tests that time an HTTP
    answer through it (`HTTP_PERF`; everything runs through it, so its import closure would be every perf
    test). Another perf path: the perf tests whose reach holds it. Nothing reaches it (a deleted file, a
    process no test starts): every perf test, never none."""
    if path in HTTP_STACK:
        also = ALSO_PERF.get(path, ())
        return {
            node: "the HTTP stack" if node in HTTP_PERF else "logged by the engine or the gateway"
            for node in tree.perf
            if node in HTTP_PERF or node.split("::")[0] in also
        }
    module = module_of(path)
    files = sorted({node.split("::")[0] for node in tree.perf})
    hit = {f for f in files if module is not None and module in perf_reach(f, tree)}
    if not hit:
        return dict.fromkeys(tree.perf, "no perf test reaches it: every perf test")
    return {node: "reached by its perf test file" for node in tree.perf if node.split("::")[0] in hit}


@dataclass(frozen=True, slots=True)
class MigrationRead:
    """What a migration touches: its own tables, those its DDL links to (and why), or why it can't be told."""

    tables: frozenset[str] = frozenset()
    via: Mapping[str, frozenset[str]] = field(default_factory=dict)  # a linked table -> what links it
    unread: str = ""

    @property
    def every(self) -> frozenset[str]:
        return self.tables | frozenset(self.via)


def read_migration(path: str, tree: Tree) -> MigrationRead:
    source = tree.sources.get(path)
    if source is None:
        return MigrationRead(unread="its source isn't in the tree (deleted)")
    read = migration_tables(source, known_tables(tree))
    if read.unread:
        return MigrationRead(unread=f"a name it can't tell ({read.unread[0]})")
    links, uses = trigger_links(tree)
    via: dict[str, set[str]] = {}
    for table in read.tables:
        for linked in links.get(table, set()) - read.tables:
            via.setdefault(linked, set()).add(f"a function its DDL calls reads {table}")
    for function in sorted(read.functions):
        if not uses.get(function):
            return MigrationRead(unread=f"{function}() is called by no table's DDL it can see")
        for linked in uses[function] - read.tables:
            via.setdefault(linked, set()).add(f"its DDL calls {function}()")
    if not read.tables and not via:
        return MigrationRead(unread="it names no table a migration creates")
    return MigrationRead(read.tables, {t: frozenset(w) for t, w in via.items()})


def _migration_perf(path: str, read: MigrationRead, tree: Tree, out: Selection) -> dict[str, str]:
    """D2: every perf test when a table it touches is the bid transaction's, or when that can't be told
    (review M2: never none on a migration it can't read)."""
    bid = sorted(read.every & BID_TABLES)
    if read.unread:
        why = f"{path}: {read.unread}: every perf test"
    elif bid:
        why = f"{path}: touches {', '.join(bid)}, of the bid transaction: every perf test"
    else:
        return {}
    out.perf_paths.append(path)
    return dict.fromkeys(tree.perf, why)


def _select_migration(path: str, tree: Tree, out: Selection) -> dict[str, str]:
    """Add what a new migration selects (B13d); return its perf node ids and why (D2)."""
    read = read_migration(path, tree)
    if read.unread:
        out.full.append(f"{path}: {read.unread}: every slow test")
        return _migration_perf(path, read, tree, out)
    tables = set(read.every)
    owners = table_owners(tables, tree)
    shared: dict[str, set[str]] = {}  # a module that imports a file outside the modules that names a table
    for owner in sorted(owners):
        if not owner.endswith("/") and owner.startswith("app/") and (module := module_of(owner)) is not None:
            for unit in importing_units(module, tree):  # review M6: the routes of the modules that use it
                shared.setdefault(unit.replace(".", "/") + "/", set()).add(owner)
    lines = [f"touches {', '.join(sorted(read.tables)) or 'no table itself'}"]
    lines += [f"  + {table} ({'; '.join(sorted(whys))})" for table, whys in sorted(read.via.items())]
    lines += [f"  named by {owner} ({', '.join(sorted(named))})" for owner, named in sorted(owners.items())]
    lines += [f"  through {owner}: {', '.join(sorted(via))}" for owner, via in sorted(shared.items())]
    out.migrations[path] = lines

    def take(test: str, why: str) -> None:
        if test in tree.slow:
            out.add(test, f"{path}: {why}")

    def code(owner: str, label: str) -> None:
        if owner.endswith("/"):
            unit = owner.removesuffix("/").replace("/", ".")
            for test, why in graph_reasons(unit, tree).items():
                take(test, f"{label}: {why}")
            for test, why in route_reasons(unit, tree).items():
                take(test, f"{label}: {why}")
        elif (module := module_of(owner)) is not None:
            for test, why in graph_reasons(module, tree).items():
                take(test, f"{label}: {why}")

    for test in migration_tests(tree):
        take(test, "a migration test")
    for owner, named in sorted(owners.items()):
        code(owner, f"{', '.join(sorted(named))} → {owner}")
    for owner, via in sorted(shared.items()):
        code(owner, f"{', '.join(sorted(via))} → {owner}")
    for test, why in table_reasons(tables, tree).items():
        take(test, why)
    return _migration_perf(path, read, tree, out)


def _select_one(path: str, tree: Tree, out: Selection) -> dict[str, str]:
    """Add what `path` selects; return every test file it reaches (slow or perf), for perf."""
    reached: dict[str, str] = {}

    def take(test: str, why: str) -> None:
        reached.setdefault(test, f"{path}: {why}")
        if test in tree.slow:
            out.add(test, f"{path}: {why}")

    if path.endswith("conftest.py"):  # a folder's own: that folder (tests/conftest.py is in FULL)
        folder = path.removesuffix("conftest.py")
        for test in _test_files(tree):
            if test.startswith(folder):
                take(test, f"under {folder}")
    for glob, folder in FOLDERS:
        if fnmatch.fnmatchcase(path, glob):
            for test in _test_files(tree):
                if test.startswith(folder):
                    take(test, f"in {folder}")
    if path in tree.slow or any(node.startswith(f"{path}::") for node in tree.perf):
        take(path, "changed")
    reader = _matches(path, (glob for glob, _ in READERS))
    targets = [module for glob, helper in READERS if glob == reader and (module := module_of(helper))]
    if (module := module_of(path)) is not None and module in tree.imports:
        targets.append(module)
    for target in targets:
        prefix = "" if target == module else f"read by {path_of(target, tree)}, "
        for test, why in graph_reasons(target, tree).items():
            take(test, prefix + why)
        if (unit := app_module(target)) is not None:
            for test, why in route_reasons(unit, tree).items():
                take(test, why)
    return reached


# ---------------------------------------------------------------- the repository
def git(*args: str, cwd: Path = ROOT) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)  # noqa: S603, S607  # nosec B603 B607
    return done.stdout


def changed_paths(
    *, base: str = "main", diff: str | None = None, cwd: Path = ROOT, only_added: bool = False
) -> list[str]:
    """A past range's files (`A..B`), or the working tree against its merge base with `base`, untracked
    files included. No rename detection: a renamed file is its old path (deleted) and its new one (added).
    `only_added`: the paths that don't exist at the start (B13d: a new migration, not an applied one)."""
    flags = ["--name-only", "--no-renames", *(["--diff-filter=A"] if only_added else [])]
    if diff is not None:
        start, _, end = diff.partition("..")
        return sorted(set(git("diff", *flags, start, end or "HEAD", cwd=cwd).split()))
    fork = git("merge-base", base, "HEAD", cwd=cwd).strip()
    tracked = git("diff", *flags, fork, cwd=cwd).split()
    untracked = git("ls-files", "--others", "--exclude-standard", cwd=cwd).split()
    return sorted(set(tracked) | set(untracked))


def added_paths(*, base: str = "main", diff: str | None = None, cwd: Path = ROOT) -> list[str]:
    return changed_paths(base=base, diff=diff, cwd=cwd, only_added=True)


def collect(marks: str, cwd: Path = ROOT) -> list[str]:
    """Node ids pytest collects under `marks` (no coverage, no cache)."""
    argv = [
        sys.executable,
        "-m",
        "pytest",
        "--collect-only",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:cov",
        "-m",
        marks,
    ]
    done = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603
    if done.returncode not in (0, 5):
        raise RuntimeError(f"collecting {marks!r} failed (exit {done.returncode}):\n{done.stdout[-2000:]}")
    return [line.strip() for line in done.stdout.splitlines() if "::" in line and not line.startswith(" ")]


def load_tree(cwd: Path = ROOT) -> Tree:
    import grimp

    graph = grimp.build_graph(*PACKAGES, cache_dir=None)
    imports = {m: frozenset(graph.find_modules_directly_imported_by(m)) for m in graph.modules}
    slow: dict[str, int] = {}
    for node in collect(SLOW_MARKS, cwd):
        file = node.split("::")[0]
        slow[file] = slow.get(file, 0) + 1
    sources = {
        str(p.relative_to(cwd)): p.read_text(encoding="utf-8")
        for folder in ("app", "tests", "tools", "migrations")
        for p in (cwd / folder).rglob("*.py")
        if "__pycache__" not in p.parts
    }
    return Tree(imports=imports, slow=slow, perf=collect("perf", cwd), sources=sources)


def describe(selection: Selection, tree: Tree) -> str:
    """What the gate picked and why, for the report."""
    lines: list[str] = []
    if selection.full:
        total = sum(tree.slow.values())
        lines.append(f"slow tests: every one ({len(tree.slow)} files, {total} tests), because")
        lines.extend(f"  {why}" for why in selection.full)
    else:
        count = sum(tree.slow.get(test, 0) for test in selection.files)
        total = sum(tree.slow.values())
        lines.append(
            f"slow tests: {len(selection.files)} of {len(tree.slow)} files, {count} of {total} tests"
        )
    for migration, about in sorted(selection.migrations.items()):
        lines.append(f"  new migration {migration}:")
        lines.extend(f"    {line}" for line in about)
    for test, whys in sorted(selection.files.items()):
        lines.append(f"  {test}  [{tree.slow.get(test, '?')}]")
        lines.extend(f"      {why}" for why in whys)
    if selection.perf_paths:
        lines.append(f"perf paths: {', '.join(selection.perf_paths)}")
        lines.append(
            f"perf tests: {len(selection.perf)}" + ("" if selection.perf else " (none reaches them)")
        )
        for node, whys in sorted(selection.perf.items()):
            lines.append(f"  {node}")
            lines.extend(f"      {why}" for why in whys)
    else:
        lines.append("perf: no perf path changed")
    if selection.nothing:
        lines.append("select no slow test: " + ", ".join(selection.nothing))
    lines.extend(selection.notes)
    return "\n".join(lines)


def arguments(
    argv: Sequence[str] | None = None, prog: str = "python -m tools.selection"
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument(
        "--base", default="main", help="compare the working tree with its merge base with this"
    )
    parser.add_argument("--diff", help="a past range instead, A..B")
    parser.add_argument(
        "--not-code", action="append", default=[], help="a changed path that isn't a code change"
    )
    parser.add_argument("--extra", action="append", default=[], help="a slow test file or id to run as well")
    parser.add_argument(
        "--no-perf", action="store_true", help="(make gate) print the perf tests, don't run them"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="(make gate) print the selection and the steps"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = arguments(argv)
    tree = load_tree()
    changed = changed_paths(base=args.base, diff=args.diff)
    added = added_paths(base=args.base, diff=args.diff)
    print(describe(select(changed, tree, added=added, not_code=args.not_code, extra=args.extra), tree))
    return 0


if __name__ == "__main__":
    sys.exit(main())
