"""B13b criteria 1 and 4, B13d criteria 1 and 3: `make gate`'s selection is a pure function of the changed
paths and the tree.

A small fake tree: modules (`bids` uses `wallet` through its interface; `users`, `flags`), a shared file, an
entrypoint, test helpers, a conftest that hands out a fixture, a router, an applied migration with a trigger
function, and the slow and perf tests that use them."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from tools import selection as s

IMPORTS: Mapping[str, frozenset[str]] = {
    name: frozenset(deps)
    for name, deps in {
        "app.shared.config": {"app.core.schedule"},
        "app.shared.db": {"app.shared.config"},
        "app.core.schedule": set(),
        "app.modules.wallet.interface": {"app.modules.wallet.service"},
        "app.modules.wallet.service": {"app.modules.wallet.repo", "app.shared.db"},
        "app.modules.wallet.repo": set(),
        "app.modules.bids.interface": {"app.modules.bids.service"},
        "app.modules.bids.service": {"app.modules.wallet.interface", "app.shared.config"},
        "app.modules.bids.router": {"app.modules.bids.service", "app.shared.idempotency"},
        "app.shared.idempotency": set(),
        "app.modules.drops.interface": {"app.shared.db"},
        "app.entrypoints.api": {"app.modules.bids.router", "app.modules.wallet.interface"},
        "tests._api": {"app.entrypoints.api", "app.modules.wallet.interface", "tests._db"},
        "tests._db": {"app.shared.db"},
        "tests._bidders": {"tests._api"},
        "tests.conftest": {"tests._api", "tests._db"},
        "tests.integration.test_wallet": {"app.modules.wallet.interface"},
        "tests.integration.test_repo": {"app.modules.wallet.repo"},
        "tests.integration.test_bids": {"app.modules.bids.interface"},
        "tests.integration.test_drops": {"app.modules.drops.interface"},
        "tests.integration.test_config": {"app.shared.config"},
        "tests.integration.test_http": {"tests._api"},
        "tests.integration.test_bid_http": {"tests._bidders"},
        "tests.integration.test_setup_only": {"tests._bidders"},
        "tests.integration.test_fixture_only": set(),
        "tests.integration.test_startup": {"app.entrypoints.api"},
        "tests.contract.test_shapes": {"tests._api"},
        "tests.ingress.test_ingress": set(),
        "tests.meta.test_gates": set(),
        "tests.concurrency.test_perf": {"app.modules.bids.service", "tests._bidders"},
        "tests.concurrency.test_close": {"tests._engine"},
        "tests.concurrency.test_fanout": {"tests._db"},
        "tests._engine": {"app.entrypoints.engine"},
        "app.entrypoints.engine": {"app.modules.lifecycle.interface"},
        "app.modules.lifecycle.interface": {"app.modules.lifecycle.service"},
        "app.modules.lifecycle.service": {"app.modules.wallet.interface"},
        "app.entrypoints.gateway": {"app.modules.live.hub"},
        "app.modules.live.hub": set(),
        "tools.dev_flags": set(),
        # B13d
        "app.modules.users.interface": {"app.modules.users.repo"},
        "app.modules.users.repo": set(),
        "app.modules.flags.interface": {"app.modules.flags.service"},
        "app.modules.flags.service": set(),
        "tests.integration.test_users": {"app.modules.users.interface"},
        "tests.integration.test_flags": {"app.modules.flags.interface"},
        "tests.integration.test_migrations": {"tests._db"},
        "tests.integration.test_db_roles": {"tests._db"},
        "tests.integration.test_guards": set(),
        "tests.integration.test_seeded": {"tests._db"},
    }.items()
}
SLOW = {
    "tests/integration/test_wallet.py": 3,
    "tests/integration/test_repo.py": 1,
    "tests/integration/test_bids.py": 2,
    "tests/integration/test_drops.py": 1,
    "tests/integration/test_config.py": 1,
    "tests/integration/test_http.py": 4,
    "tests/integration/test_bid_http.py": 2,
    "tests/integration/test_setup_only.py": 1,
    "tests/integration/test_fixture_only.py": 1,
    "tests/integration/test_startup.py": 1,
    "tests/contract/test_shapes.py": 5,
    "tests/ingress/test_ingress.py": 1,
    "tests/meta/test_gates.py": 1,
    "tests/concurrency/test_perf.py": 1,
    "tests/integration/test_users.py": 2,
    "tests/integration/test_flags.py": 1,
    "tests/integration/test_migrations.py": 3,
    "tests/integration/test_db_roles.py": 2,
    "tests/integration/test_guards.py": 1,
    "tests/integration/test_seeded.py": 1,
}
PERF = (
    "tests/concurrency/test_perf.py::test_bid_p95",
    "tests/concurrency/test_close.py::test_close_p95",
    "tests/concurrency/test_fanout.py::test_fanout_p95",
    *s.HTTP_PERF,
)
SOURCES = {
    "tests/conftest.py": "from tests._api import api\nfrom tests._db import clean_db\n",
    "tests/_bidders.py": (
        "from tests._api import ApiRig\n\n"
        "async def live_drop(api):\n    return 1\n\n"
        "async def post_bid(api, drop_id):\n"
        '    return await api.client.post(f"/v1/drops/{drop_id}/bids")\n'
    ),
    "tests/_api.py": 'async def api():\n    yield 1\n\nclass ApiRig:\n    path = "/v1/me"\n',
    "tests/_db.py": (
        "def clean_db():\n    return 1\n\n"
        "def alembic_config(url):\n    return url\n\n"
        'async def insert_user(conn):\n    await conn.execute("INSERT INTO users (id) VALUES (1)")\n'
    ),
    "app/modules/bids/router.py": (
        "from fastapi import APIRouter\n"
        'router = APIRouter(tags=["bids"])\n\n'
        '@router.post("/drops/{dropId}/bids", status_code=201)\n'
        "async def place(dropId: str) -> None: ...\n"
    ),
    "tests/integration/test_bid_http.py": (
        "from tests._bidders import live_drop, post_bid\n\n"
        "async def test_a(api):\n    await post_bid(api, 1)\n"
    ),
    "tests/integration/test_setup_only.py": (
        "from tests._bidders import live_drop\n\nasync def test_a(api):\n    await live_drop(api)\n"
    ),
    "tests/integration/test_http.py": (
        'async def test_a(api):\n    await api.client.post("/v1/drops/not-a-uuid/bids")\n'
    ),
    "tests/integration/test_fixture_only.py": "async def test_a(clean_db):\n    pass\n",
    "tests/concurrency/test_perf.py": "from tests._bidders import post_bid\n",
    "tests/concurrency/test_fanout.py": 'GATEWAY = "app.entrypoints.gateway:app"  # uvicorn runs it\n',
    # B13d: the SQL the code and the tests hold, and an applied migration
    "app/modules/users/repo.py": 'ROW = "SELECT id FROM users WHERE id = :id"\n',
    "app/modules/wallet/repo.py": (
        '"""Prose isn\'t SQL: this module never reads FROM users."""\n'
        'DEBIT = "UPDATE wallets SET balance_santim = balance_santim - :amount"\n'
    ),
    "app/modules/bids/service.py": 'PLACE = "INSERT INTO bids (id) VALUES (:id)"\n',
    "app/modules/flags/service.py": "READ = \"SELECT enabled FROM feature_flags WHERE key = 'X'\"\n",
    "tools/dev_flags.py": 'ON = "UPDATE feature_flags SET enabled = true"\n',
    "tools/timing_scan.py": 'def why(caller: str) -> str:\n    return f"reached from {caller}"\n',
    "app/shared/idempotency.py": 'STORE = "INSERT INTO idempotency_keys (k) VALUES (:k)"\n',
    "tests/integration/test_migrations.py": "from tests._db import alembic_config\n",
    "tests/integration/test_guards.py": (
        'async def test_a(conn):\n    await conn.execute("INSERT INTO users (id) VALUES (1)")\n'
    ),
    "tests/integration/test_seeded.py": (
        "from tests._db import insert_user\n\nasync def test_a(conn):\n    await insert_user(conn)\n"
    ),
    "migrations/versions/0001_initial.py": '''"""Initial. Prose: DROP TABLE drops is not read."""
from alembic import op

APPEND_ONLY = ("bids",)
UPGRADE = (
    "CREATE TABLE users (id uuid PRIMARY KEY)",
    "CREATE FUNCTION positive(x int) RETURNS boolean LANGUAGE sql AS $$ SELECT x > 0 $$",
    "CREATE TABLE wallets (user_id uuid REFERENCES users, balance int CHECK (positive(balance)))",
    "CREATE TABLE idempotency_keys (k text PRIMARY KEY)",
    "CREATE TABLE notes (id uuid PRIMARY KEY)",
    "CREATE TABLE bids (id uuid PRIMARY KEY, user_id uuid REFERENCES users)",
    "CREATE TABLE feature_flags (key text PRIMARY KEY, enabled boolean NOT NULL)",
    """
    CREATE FUNCTION require_feature_flag() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      PERFORM 1 FROM public.feature_flags f WHERE f.key = TG_ARGV[0] AND f.enabled;
      RETURN NEW;
    END $$
    """,
    "CREATE TRIGGER bids_paid_flag BEFORE INSERT ON bids FOR EACH ROW "
    "EXECUTE FUNCTION require_feature_flag('PAID_BIDDING_ENABLED')",
    *(
        f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
        "FOR EACH ROW EXECUTE FUNCTION forbid_mutation()"
        for t in APPEND_ONLY
    ),
)


def upgrade() -> None:
    for stmt in UPGRADE:
        op.execute(stmt)
''',
}
TREE = s.Tree(imports=IMPORTS, slow=SLOW, perf=PERF, sources=SOURCES)
MIGRATION_TESTS = {"tests/integration/test_migrations.py", "tests/integration/test_db_roles.py"}
NEW = "migrations/versions/0002_new.py"


def pick(*changed: str, tree: s.Tree = TREE, **kwargs: object) -> s.Selection:
    return s.select(list(changed), tree, **kwargs)  # type: ignore[arg-type]


# ---------------------------------------------------------------- criterion 1: the graph
def test_direct_import_of_any_file_of_the_module() -> None:
    """A change in `wallet/repo.py` is module `wallet`: a test importing `wallet.interface` counts too."""
    chosen = pick("app/modules/wallet/repo.py")
    assert chosen.files["tests/integration/test_repo.py"] == [
        "app/modules/wallet/repo.py: imports app.modules.wallet.repo"
    ]
    assert chosen.files["tests/integration/test_wallet.py"] == [
        "app/modules/wallet/repo.py: imports app.modules.wallet.interface"
    ]


def test_through_another_modules_interface() -> None:
    chosen = pick("app/modules/wallet/service.py")
    assert chosen.files["tests/integration/test_bids.py"] == [
        "app/modules/wallet/service.py: through app.modules.bids.interface"
    ]


def test_walk_ends_at_a_shared_file() -> None:
    """`db.py` imports `config.py`: a test reaching `db.py` through an interface doesn't count for
    `config.py`, one whose module imports `config.py` itself does."""
    chosen = pick("app/shared/config.py")
    assert "tests/integration/test_drops.py" not in chosen.files  # drops -> db -> config
    assert "tests/integration/test_bids.py" in chosen.files  # bids.service imports config
    assert chosen.files["tests/integration/test_config.py"] == [
        "app/shared/config.py: imports app.shared.config"
    ]
    assert "tests/integration/test_drops.py" in pick("app/shared/db.py").files


def test_walk_never_enters_entrypoints_or_helpers() -> None:
    """`tests._api` imports the wallet interface and `app.entrypoints.api`: its users don't count."""
    chosen = pick("app/modules/wallet/service.py")
    assert "tests/integration/test_http.py" not in chosen.files
    assert "tests/contract/test_shapes.py" not in chosen.files
    assert "tests/integration/test_startup.py" not in chosen.files


def test_entrypoint_file_selects_its_direct_importers() -> None:
    chosen = pick("app/entrypoints/api.py")
    assert set(chosen.files) == {"tests/integration/test_startup.py"}


def test_shared_ground_selects_every_slow_test() -> None:
    """B13d: `migrations/` left the list; `migrations/env.py` and `alembic.ini` joined it."""
    for path in (
        "tests/conftest.py",
        "pyproject.toml",
        "uv.lock",
        "docker-compose.yml",
        "docker-compose.test.yml",
        "migrations/env.py",
        "alembic.ini",
    ):
        chosen = pick(path, "docs/x.md")
        assert chosen.full == [f"{path}: shared ground (every slow test)"], path


def test_docs_only_selects_no_slow_test() -> None:
    chosen = pick("docs/tasks/B13b/plan.md", "CLAUDE.md", "app/modules/bids/README.md", "Makefile")
    assert (chosen.full, chosen.files, chosen.perf_paths, chosen.perf) == ([], {}, [], {})
    assert chosen.nothing == [
        "CLAUDE.md",
        "Makefile",
        "app/modules/bids/README.md",
        "docs/tasks/B13b/plan.md",
    ]


def test_folder_conftest_selects_its_folder() -> None:
    chosen = pick("tests/ingress/conftest.py")
    assert set(chosen.files) == {"tests/ingress/test_ingress.py"}
    assert chosen.full == []


def test_path_rules() -> None:
    assert set(pick("contracts/openapi.yaml").files) == {"tests/contract/test_shapes.py"}
    assert set(pick("infra/deploy/nginx/nginx.conf").files) == {"tests/ingress/test_ingress.py"}
    assert set(pick("tools/board.py").files) == {"tests/meta/test_gates.py"}
    assert set(pick("tests/meta/timed_in_verify.py").files) == {"tests/meta/test_gates.py"}
    assert pick("infra/README.md").files == {}
    assert set(pick("tests/integration/test_repo.py").files) == {"tests/integration/test_repo.py"}


def test_helper_change_reaches_through_helpers_and_fixtures() -> None:
    """Test code: `tests._bidders` imports `tests._api`, and the conftest hands out `api` from it by name."""
    chosen = pick("tests/_api.py")
    assert chosen.files["tests/integration/test_http.py"] == ["tests/_api.py: imports tests._api"]
    assert chosen.files["tests/integration/test_bid_http.py"] == ["tests/_api.py: through tests._bidders"]
    assert "tests/contract/test_shapes.py" in chosen.files
    fixture = pick("tests/_db.py")
    assert fixture.files["tests/integration/test_fixture_only.py"] == [
        "tests/_db.py: asks for fixture clean_db (tests/conftest.py)"
    ]


def test_data_read_by_a_helper() -> None:
    """`tests/_db.py` reads `infra/postgres/init/01-roles.sql` into every test database."""
    chosen = pick("infra/postgres/init/01-roles.sql")
    assert chosen.files["tests/integration/test_fixture_only.py"] == [
        "infra/postgres/init/01-roles.sql: read by tests/_db.py, "
        "asks for fixture clean_db (tests/conftest.py)"
    ]


# ---------------------------------------------------------------- criterion 2's miss: routes
def test_route_rule_own_source_and_helper_symbols() -> None:
    """A bid-path change selects the tests that bid over HTTP, in their own source or through `post_bid`, and
    not the one that only imports `live_drop` from the same helper."""
    chosen = pick("app/modules/bids/service.py")
    assert (
        "app/modules/bids/service.py: calls /v1/drops/{dropId}/bids"
        in chosen.files["tests/integration/test_http.py"]
    )
    assert chosen.files["tests/integration/test_bid_http.py"] == [
        "app/modules/bids/service.py: calls /v1/drops/{dropId}/bids through tests._bidders.post_bid"
    ]
    assert "tests/integration/test_setup_only.py" not in chosen.files


def test_routes_parsed_from_a_router() -> None:
    source = (
        "from fastapi import APIRouter\n"
        'router = APIRouter(prefix="/admin", tags=["admin"])\n'
        '@router.get("/drops")\nasync def a() -> None: ...\n'
        '@router.post("/drops/{dropId}/{action}")\nasync def b() -> None: ...\n'
        "def helper() -> None: ...\n"
    )
    assert s.routes(source) == ["/v1/admin/drops", "/v1/admin/drops/{dropId}/{action}"]


@pytest.mark.parametrize(
    ("text", "hit"),
    [
        ('"/v1/drops/{drop}/bids"', True),
        ("f'/v1/drops/{ran.drop_id}/bids'", True),
        ('"/v1/drops/not-a-uuid/bids?x=1"', True),
        ('"/v1/drops/{drop}/bids/more"', False),
        ('"/v1/drops"', False),
    ],
)
def test_route_pattern_matches_a_named_route(text: str, hit: bool) -> None:
    assert bool(s.route_pattern("/v1/drops/{dropId}/bids").search(text)) is hit


def test_route_pattern_doesnt_match_a_longer_path() -> None:
    assert not s.route_pattern("/v1/drops").search('"/v1/drops/{drop}"')
    assert s.route_pattern("/v1/drops").search('"/v1/drops?status=live"')


def test_api_prefix_matches_the_app() -> None:
    from app.entrypoints.api import API_PREFIX

    assert s.API_PREFIX == API_PREFIX


# ---------------------------------------------------------------- overrides
def test_not_code_and_extra_are_printed() -> None:
    chosen = pick(
        "pyproject.toml", "uv.lock", not_code=["pyproject.toml", "uv.lock"], extra=["tests/x.py::test_y"]
    )
    assert chosen.full == []
    assert chosen.files == {"tests/x.py::test_y": ["given (--extra)"]}
    shown = s.describe(chosen, TREE)
    assert "pyproject.toml: counted as no code change (--not-code)" in shown
    assert "uv.lock: counted as no code change (--not-code)" in shown
    assert "given (--extra)" in shown


def test_describe_names_every_file_and_why() -> None:
    shown = s.describe(pick("app/modules/wallet/service.py"), TREE)
    assert "slow tests: 3 of 20 files, 6 of 35 tests" in shown
    assert "tests/integration/test_bids.py  [2]" in shown
    assert "through app.modules.bids.interface" in shown
    assert "perf: no perf path changed" in shown


# ---------------------------------------------------------------- criterion 4: perf only on perf paths
def test_perf_only_for_perf_paths() -> None:
    off = pick("app/modules/wallet/service.py", "contracts/openapi.yaml")
    assert (off.perf_paths, off.perf) == ([], {})
    on = pick("app/modules/bids/service.py")
    assert on.perf_paths == ["app/modules/bids/service.py"]
    assert set(on.perf) == {"tests/concurrency/test_perf.py::test_bid_p95"}


def test_http_stack_selects_the_http_perf_tests() -> None:
    """The owner's example: an `api.py` middleware change reaches the tests that time an HTTP answer, not
    every perf test that happens to build the app."""
    for path in s.HTTP_STACK:
        chosen = pick(path)
        assert chosen.perf_paths == [path]
        assert set(chosen.perf) == set(s.HTTP_PERF), path
    assert "tests/concurrency/test_perf.py::test_bid_p95" not in pick("app/entrypoints/api.py").perf


def test_perf_reach_walks_helpers_entrypoints_and_started_processes() -> None:
    """concurrency-clock BLOCKER 1, MAJOR 2: perf has none of the slow tests' cuts. The close test reaches the
    engine through `tests._engine`, and lifecycle and wallet through the engine; the fanout test starts the
    gateway as a process, which only its source names."""
    assert set(pick("app/entrypoints/engine.py").perf) == {"tests/concurrency/test_close.py::test_close_p95"}
    assert "tests/concurrency/test_close.py::test_close_p95" in pick("app/modules/lifecycle/service.py").perf
    assert set(pick("app/modules/live/hub.py").perf) == {"tests/concurrency/test_fanout.py::test_fanout_p95"}
    assert set(pick("app/entrypoints/gateway.py").perf) == {
        "tests/concurrency/test_fanout.py::test_fanout_p95"
    }


def test_a_perf_path_nothing_reaches_runs_every_perf_test() -> None:
    """Never a perf path with no perf: a deleted file, or one no test reaches, runs every perf test."""
    chosen = pick("app/modules/registrations/gone.py")
    assert set(chosen.perf) == set(PERF)
    assert chosen.perf[PERF[0]] == [
        "app/modules/registrations/gone.py: no perf test reaches it: every perf test"
    ]


def test_a_changed_perf_test_file_is_named() -> None:
    chosen = pick("tests/concurrency/test_perf.py")
    assert chosen.perf == {}
    assert chosen.notes == [
        "tests/concurrency/test_perf.py: a changed perf test file, 1 perf tests, "
        "not run (no perf path changed)"
    ]
    helper = pick("tests/_engine.py")
    assert helper.notes == [
        "tests/_engine.py: test code perf tests use, 1 perf tests, not run (no perf path changed)"
    ]


def test_logging_reaches_the_engine_and_gateway_perf_too() -> None:
    chosen = pick("app/shared/logging.py")
    assert set(chosen.perf) == {*s.HTTP_PERF}  # the fake tree's perf files have other names
    assert s.ALSO_PERF["app/shared/logging.py"] == (
        "tests/concurrency/test_engine_close_latency.py",
        "tests/concurrency/test_gateway_fanout_load.py",
    )


def test_readme_on_a_perf_path_needs_no_perf() -> None:
    assert pick("app/modules/bids/README.md").perf_paths == []


def test_a_full_slow_set_doesnt_widen_perf() -> None:
    chosen = pick("uv.lock", "app/entrypoints/api.py")
    assert chosen.full and set(chosen.perf) == set(s.HTTP_PERF)


@pytest.mark.parametrize(
    ("path", "perf"),
    [
        ("app/modules/bids/service.py", True),
        ("app/modules/registrations/repo.py", True),
        ("app/entrypoints/engine.py", True),
        ("app/modules/lifecycle/service.py", True),
        ("app/entrypoints/gateway.py", True),
        ("app/modules/live/hub.py", True),
        ("app/modules/topups/webhooks.py", True),
        ("app/modules/topups/router.py", True),
        ("app/entrypoints/api.py", True),
        ("app/shared/logging.py", True),
        ("app/modules/wallet/service.py", False),
        ("app/modules/topups/service.py", False),
        ("app/entrypoints/worker.py", False),
        ("app/shared/config.py", False),
    ],
)
def test_perf_paths(path: str, perf: bool) -> None:
    assert (pick(path).perf_paths == [path]) is perf


# ---------------------------------------------------------------- names
def test_module_names() -> None:
    assert s.module_of("app/modules/bids/service.py") == "app.modules.bids.service"
    assert s.module_of("app/modules/bids/__init__.py") == "app.modules.bids"
    assert s.module_of("docs/x.py") is None and s.module_of("app/x.md") is None
    assert s.app_module("app.modules.bids.service") == "app.modules.bids"
    assert s.app_module("app.shared.config") is None
    assert s.is_helper("tests._api") and s.is_helper("tests.concurrency._flood_client")
    assert not s.is_helper("tests.integration.test_x") and not s.is_helper("tests.__init__")


# ---------------------------------------------------------------- B13d: a new migration
def new_migration(source: str, *more: str, path: str = NEW) -> s.Selection:
    """A diff that adds the migration `source` at `path` (and changes `more`)."""
    tree = s.Tree(imports=IMPORTS, slow=SLOW, perf=PERF, sources={**SOURCES, path: source})
    return s.select([path, *more], tree, added=[path])


ALTER_USERS = '''"""Adds a nickname. Prose isn't read: ALTER TABLE wallets, FROM bids."""
from alembic import op


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN nickname text")  # a comment: UPDATE wallets
'''


def test_new_migration_selects_its_tables_code_and_tests() -> None:
    """Criterion 1: altering `users` runs the migration tests, the users module's slow tests, and the tests
    that name `users` in their SQL (their own, or a helper's they call: D5), and no other module's."""
    chosen = new_migration(ALTER_USERS)
    assert chosen.full == []
    assert set(chosen.files) == {
        *MIGRATION_TESTS,
        "tests/integration/test_users.py",
        "tests/integration/test_guards.py",
        "tests/integration/test_seeded.py",
    }
    assert chosen.files["tests/integration/test_users.py"] == [
        f"{NEW}: users → app/modules/users/: imports app.modules.users.interface"
    ]
    assert chosen.files["tests/integration/test_guards.py"] == [f"{NEW}: names table users"]
    assert chosen.files["tests/integration/test_seeded.py"] == [
        f"{NEW}: names table users through tests._db.insert_user"
    ]
    assert chosen.migrations[NEW] == ["touches users", "  named by app/modules/users/ (users)"]


def test_new_migration_selects_the_migration_tests() -> None:
    """`MIGRATION_TESTS` by name, and every slow test file that runs the migrations (`alembic_config`)."""
    chosen = new_migration(ALTER_USERS)
    assert s.migration_tests(TREE) == sorted(MIGRATION_TESTS)
    for test in MIGRATION_TESTS:
        assert chosen.files[test] == [f"{NEW}: a migration test"]


def test_a_new_table_nothing_names_runs_the_migration_tests() -> None:
    source = (
        "import sqlalchemy as sa\nfrom alembic import op\n\n\ndef upgrade() -> None:\n"
        '    op.create_table("otp_codes", sa.Column("id", sa.Uuid(), primary_key=True))\n'
    )
    chosen = new_migration(source)
    assert chosen.full == [] and set(chosen.files) == MIGRATION_TESTS
    assert chosen.migrations[NEW] == ["touches otp_codes"]


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        (
            'def upgrade() -> None:\n    op.execute("SELECT 1")\n',
            "it names no table a migration creates",
        ),
        (
            'def upgrade() -> None:\n    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")\n',
            "a name it can't tell (CREATE EXTENSION IF NOT EXISTS pgcrypto)",
        ),
        (
            "from migrations.names import TABLES\n\n"
            'GRANTS = [f"GRANT SELECT ON {t} TO drop_readonly" for t in TABLES]\n',
            "a name it can't tell (ON {…})",
        ),
        (
            'def upgrade(table: str) -> None:\n    op.execute(f"ALTER TABLE {table} ADD COLUMN x int")\n',
            "a name it can't tell (ALTER TABLE {…})",
        ),
        (
            "import sqlalchemy as sa\n\n\ndef upgrade() -> None:\n"
            '    op.add_column("nowhere", sa.Column("x", sa.Text()))\n',
            "a name it can't tell (op.add_column(…) names no table a migration creates)",
        ),
        (  # review M5: a statement past any one table, beside one that names a table
            "UPGRADE = (\"ALTER ROLE drop_app SET lock_timeout = '50ms'\", "
            '"ALTER TABLE notes ADD COLUMN y int")\n',
            "a name it can't tell (ALTER ROLE drop_app SET lock_timeout = '50ms')",
        ),
        (
            'UPGRADE = ("REVOKE SELECT ON ALL TABLES IN SCHEMA public FROM x", '
            '"ALTER TABLE notes ADD COLUMN y int")\n',
            "a name it can't tell (REVOKE SELECT ON ALL TABLES IN SCHEMA public FROM x)",
        ),
        (
            "UPGRADE = (\"DO $$ BEGIN EXECUTE format('TRUNCATE %I', 'notes'); END $$\", "
            '"ALTER TABLE notes ADD COLUMN y int")\n',
            "a name it can't tell (EXECUTE format('TRUNCATE %I', 'notes'); END $$)",
        ),
        (  # review n1: the same inside a one-line DO block
            "UPGRADE = (\"DO $$ BEGIN ALTER ROLE drop_app SET lock_timeout = '50ms'; END $$\", "
            '"ALTER TABLE notes ADD COLUMN y int")\n',
            "a name it can't tell (ALTER ROLE drop_app SET lock_timeout = '50ms'; END $$)",
        ),
        (
            "UPGRADE = (\"DO $$ BEGIN IF true THEN CREATE TYPE mood AS ENUM ('ok'); END IF; END $$\", "
            '"ALTER TABLE notes ADD COLUMN y int")\n',
            "a name it can't tell (CREATE TYPE mood AS ENUM ('ok'); END IF; END $$)",
        ),
        (  # review M5: a function no table's DDL calls
            'UPGRADE = ("CREATE OR REPLACE FUNCTION lonely() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$", '
            '"ALTER TABLE notes ADD COLUMN y int")\n',
            "lonely() is called by no table's DDL it can see",
        ),
        (  # review M4: a function name it computes and can't tell
            "from migrations.names import NAME\n\n"
            'UPGRADE = (f"DROP FUNCTION IF EXISTS {NAME}()", "ALTER TABLE notes ADD COLUMN y int")\n',
            "a name it can't tell (DROP FUNCTION IF EXISTS {…})",
        ),
    ],
)
def test_new_migration_it_cant_read_runs_every_slow_and_perf_test(source: str, reason: str) -> None:
    """Review M2: when its tables can't be told, neither can whether one is the bid transaction's."""
    chosen = new_migration(source)
    assert chosen.full == [f"{NEW}: {reason}: every slow test"]
    assert chosen.perf_paths == [NEW] and set(chosen.perf) == set(PERF)
    assert chosen.perf[PERF[0]] == [f"{NEW}: {reason}: every perf test"]


def test_applied_migration_runs_every_slow_test() -> None:
    """A migration that exists at the base (not in `added`): edited, deleted or renamed. `select` without
    `added` treats every changed migration so, so nothing narrows by accident."""
    applied = "migrations/versions/0001_initial.py"
    assert pick(applied, added=[NEW]).full == [
        f"{applied}: a migration already on the base (edited, deleted or renamed): every slow test"
    ]
    assert pick(NEW).full == [
        f"{NEW}: a migration already on the base (edited, deleted or renamed): every slow test"
    ]


def test_applied_migration_decides_perf_by_its_tables() -> None:
    """Review M2: an edited applied migration runs every perf test on a table of the bid transaction (0001
    creates `bids`), or when it can't be read (a deleted one), and none otherwise."""
    applied = "migrations/versions/0001_initial.py"
    chosen = pick(applied)
    assert chosen.perf_paths == [applied] and set(chosen.perf) == set(PERF)
    gone = "migrations/versions/0000_gone.py"
    assert pick(gone).perf[PERF[0]] == [f"{gone}: its source isn't in the tree (deleted): every perf test"]
    notes = "migrations/versions/0001b_notes.py"
    tree = s.Tree(
        imports=IMPORTS,
        slow=SLOW,
        perf=PERF,
        sources={**SOURCES, notes: 'X = "ALTER TABLE notes ADD y int"\n'},
    )
    assert s.select([notes], tree).perf == {}


def test_other_python_under_migrations_runs_every_slow_test() -> None:
    """Review m3: a module the migrations import changes them all."""
    assert pick("migrations/names.py").full == [
        "migrations/names.py: Python the migrations can import: every slow test"
    ]


def test_other_migrations_files_select_nothing() -> None:
    chosen = pick("migrations/script.py.mako", "migrations/README")
    assert (chosen.full, chosen.files) == ([], {})
    assert chosen.nothing == ["migrations/README", "migrations/script.py.mako"]


def test_migration_tables_reads_sql_not_prose() -> None:
    known = {"users", "wallets", "bids", "drops"}
    source = (
        '"""ALTER TABLE wallets in the docstring."""\n'
        "def upgrade() -> None:\n"
        '    """INSERT INTO bids in a function\'s docstring."""\n'
        '    op.execute("UPDATE public.users SET x = 1 FROM drops d WHERE d.id = users.drop_id")'
        "  # DELETE FROM bids\n"
        '    op.execute("TRUNCATE notes, users")\n'
    )
    read = s.migration_tables(source, known)
    assert read.tables == {"users", "drops"} and read.unread == ()


def test_migration_tables_merge_using_and_aliased_lists() -> None:
    """Review m1."""
    known = {"users", "wallets", "bids", "drops", "notes", "feature_flags"}
    source = (
        "UPGRADE = (\n"
        '    "MERGE INTO wallets w USING users u ON u.id = w.user_id WHEN MATCHED THEN DELETE",\n'
        '    "DELETE FROM bids USING drops d WHERE d.id = bids.drop_id",\n'
        '    "SELECT 1 FROM notes n, feature_flags AS f WHERE f.key = n.key",\n'
        ")\n"
    )
    assert s.migration_tables(source, known).tables == known


def test_migration_tables_computed_names() -> None:
    """`ON {t}` is the string constants `t` is bound to in the file: a tuple, a dict, a loop, a join."""
    known = {"users", "wallets", "bids", "drops", "feature_flags"}
    source = (
        'APPEND_ONLY = ("bids",)\n'
        'READ = {"wallets": "id, balance_santim"}\n'
        'MORE = APPEND_ONLY + ("drops",)\n'
        "UPGRADE = (\n"
        '    *(f"REVOKE ALL ON {t} FROM PUBLIC" for t in MORE),\n'
        '    *(f"GRANT SELECT ({cols}) ON {table} TO drop_readonly" for table, cols in READ.items()),\n'
        "    f\"TRUNCATE {', '.join(('users',))}\",\n"
        "    \"SELECT 1 FROM public.\" + 'feature_flags',\n"
        ")\n"
    )
    read = s.migration_tables(source, known)
    assert read.tables == {"bids", "drops", "wallets", "users", "feature_flags"} and read.unread == ()


def test_migration_tables_op_helpers() -> None:
    known = {"users", "wallets"}
    source = (
        "import sqlalchemy as sa\nfrom alembic import op\n\nTABLE = 'wallets'\n\n\ndef upgrade() -> None:\n"
        '    op.add_column("users", sa.Column("nickname", sa.Text()))\n'
        '    op.create_index("wallets_idx", TABLE, ["user_id"])\n'
        "    conn = op.get_bind()\n"
    )
    assert s.migration_tables(source, known).tables == {"users", "wallets"}


def test_op_helper_foreign_keys() -> None:
    """Review M3: `sa.ForeignKey("users.id")` names `users`, as `REFERENCES users` does."""
    known = {"users", "drops", "otp_codes"}
    source = (
        "import sqlalchemy as sa\n\n\ndef upgrade() -> None:\n"
        '    op.create_table("otp_codes", sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id")),\n'
        '        sa.ForeignKeyConstraint(["drop_id"], ["public.drops.id"]))\n'
    )
    assert s.migration_tables(source, known).tables == known


def test_known_tables_include_created_and_renamed() -> None:
    tree = s.Tree(
        imports={},
        slow={},
        perf=(),
        sources={
            **SOURCES,
            NEW: (
                'X = ("ALTER TABLE bids RENAME TO offers",)\n'
                'def upgrade() -> None:\n    op.rename_table("wallets", "purses")\n'
            ),
            "app/x.py": 'Q = "CREATE TABLE not_a_migration (id int)"\n',
        },
    )
    assert s.known_tables(tree) == {
        *("users", "wallets", "bids", "feature_flags", "idempotency_keys", "notes", "offers", "purses")
    }


def test_trigger_links() -> None:
    """0001's trigger on `bids` runs `require_feature_flag()`, whose body reads `feature_flags`. A `{t}`
    trigger table resolves too (`forbid_mutation` reads no table, so it links nothing), and a CHECK's function
    is called by its table's DDL (`positive()`, review M5)."""
    links, uses = s.trigger_links(TREE)
    assert links == {"feature_flags": {"bids"}}
    assert uses == {
        "require_feature_flag": {"bids"},
        "forbid_mutation": {"bids"},
        "positive": {"wallets", "users"},  # the CREATE TABLE that calls it: its REFERENCES too
    }


def test_a_trigger_link_selects_the_guarded_tables_code_and_perf() -> None:
    """B13d's risk: a migration on `feature_flags` changes what a bid does (the trigger on `bids` reads it),
    so it runs bids' slow tests; and both tables are the bid transaction's, so every perf test (D2)."""
    source = (
        "def upgrade() -> None:\n"
        "    op.execute(\"UPDATE feature_flags SET enabled = false WHERE key = 'X'\")\n"
    )
    chosen = new_migration(source)
    assert chosen.migrations[NEW] == [
        "touches feature_flags",
        "  + bids (a function its DDL calls reads feature_flags)",
        "  named by app/modules/bids/ (bids)",
        "  named by app/modules/flags/ (feature_flags)",
        "  named by tools/dev_flags.py (feature_flags)",
    ]
    assert chosen.files["tests/integration/test_flags.py"] == [
        f"{NEW}: feature_flags → app/modules/flags/: imports app.modules.flags.interface"
    ]
    assert chosen.files["tests/integration/test_bids.py"] == [
        f"{NEW}: bids → app/modules/bids/: imports app.modules.bids.interface"
    ]
    assert (
        f"{NEW}: bids → app/modules/bids/: calls /v1/drops/{{dropId}}/bids"
        in chosen.files["tests/integration/test_http.py"]
    )
    assert "tests/integration/test_users.py" not in chosen.files
    assert chosen.perf_paths == [NEW] and set(chosen.perf) == set(PERF)
    assert chosen.perf[PERF[0]] == [
        f"{NEW}: touches bids, feature_flags, of the bid transaction: every perf test"
    ]


def test_redefined_function_adds_its_tables() -> None:
    source = (
        'UPGRADE = ("""CREATE OR REPLACE FUNCTION require_feature_flag() RETURNS trigger '
        'LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$""",)\n'
    )
    chosen = new_migration(source)
    assert chosen.migrations[NEW][:2] == [
        "touches no table itself",
        "  + bids (its DDL calls require_feature_flag())",
    ]
    assert "tests/integration/test_bids.py" in chosen.files


def test_a_function_named_by_a_computed_name() -> None:
    """Review M4: `ALTER FUNCTION {name}()` over a tuple of the file is that function."""
    source = (
        'FUNCTIONS = ("require_feature_flag",)\n'
        'UPGRADE = tuple(f"ALTER FUNCTION {name}() SET search_path = pg_catalog" for name in FUNCTIONS)\n'
    )
    chosen = new_migration(source)
    assert chosen.migrations[NEW][1] == "  + bids (its DDL calls require_feature_flag())"
    assert chosen.perf_paths == [NEW]


def test_a_check_function_selects_its_table() -> None:
    """Review M5: replacing the function a CHECK calls changes that table's writes."""
    source = (
        'UPGRADE = ("CREATE OR REPLACE FUNCTION positive(x int) RETURNS boolean LANGUAGE sql '
        'AS $$ SELECT x >= 0 $$",)\n'
    )
    chosen = new_migration(source)
    assert chosen.migrations[NEW][1:3] == [
        "  + users (its DDL calls positive())",
        "  + wallets (its DDL calls positive())",
    ]
    assert "tests/integration/test_wallet.py" in chosen.files


def test_a_table_only_shared_code_names_selects_the_modules_using_it() -> None:
    """Review M6: `idempotency_keys` is named only by `app/shared/idempotency.py`; the bids router imports it,
    so the tests that bid over HTTP (every keyed write) run too."""
    chosen = new_migration('UPGRADE = ("ALTER TABLE idempotency_keys ADD COLUMN x int NOT NULL",)\n')
    assert chosen.migrations[NEW][-1] == "  through app/modules/bids/: app/shared/idempotency.py"
    assert (
        f"{NEW}: app/shared/idempotency.py → app/modules/bids/: calls /v1/drops/{{dropId}}/bids"
        in chosen.files["tests/integration/test_http.py"]
    )


def test_migration_on_other_tables_runs_no_perf() -> None:
    """Criterion 3 (D2): only a table of the bid transaction makes a migration a perf path."""
    chosen = new_migration('UPGRADE = ("ALTER TABLE notes ADD COLUMN y int",)\n')
    assert (chosen.full, chosen.perf_paths, chosen.perf) == ([], [], {})
    assert set(chosen.files) == MIGRATION_TESTS
    on_users = new_migration(ALTER_USERS)
    assert on_users.perf_paths == [NEW]  # the bid reads the bidder's handle (review M1)
    assert {"users", "bids", "ledger_entries", "wallets", "audit_log"} <= s.BID_TABLES
    assert not s.BID_TABLES & s.NOT_TIMED.keys()


def test_code_owners_by_sql() -> None:
    """D1: worked out each run. A module folder, or a file outside the modules; prose doesn't count; a name a
    file computes and can't tell counts as every table."""
    tree = s.Tree(
        imports={},
        slow={},
        perf=(),
        sources={
            **SOURCES,
            "app/shared/idempotency.py": 'Q = "INSERT INTO idempotency_keys (k) VALUES (:k)"\n',
            "app/modules/reports/build.py": 'def q(t: str) -> str:\n    return f"SELECT count(*) FROM {t}"\n',
            # review n2: an upper-case fragment with a computed table is SQL too
            "app/modules/support/repo.py": 'def frm(t: str) -> str:\n    return f" FROM {t} x "\n',
        },
    )
    owners = s.table_owners({"users", "wallets", "idempotency_keys"}, tree)
    assert "tools/timing_scan.py" not in owners  # prose with a hole isn't SQL (review M7)
    assert owners == {
        "app/modules/users/": {"users"},
        "app/modules/wallet/": {"wallets"},
        "app/shared/idempotency.py": {"idempotency_keys"},
        "app/modules/reports/": {"users", "wallets", "idempotency_keys"},
        "app/modules/support/": {"users", "wallets", "idempotency_keys"},
    }
    assert s.table_owners({"feature_flags"}, TREE)["tools/dev_flags.py"] == {"feature_flags"}


def test_describe_names_the_migration() -> None:
    chosen = new_migration(ALTER_USERS)
    shown = s.describe(chosen, s.Tree(imports=IMPORTS, slow=SLOW, perf=PERF, sources=SOURCES))
    assert f"  new migration {NEW}:\n    touches users\n      named by app/modules/users/ (users)" in shown
    assert f"perf paths: {NEW}" in shown


def test_tests_name_tables_through_computed_names() -> None:
    """Review m2: a test file's own computed names resolve; one it can't tell names every table."""
    tree = s.Tree(
        imports=IMPORTS,
        slow={**SLOW, "tests/integration/test_t1.py": 1, "tests/integration/test_t2.py": 1},
        perf=PERF,
        sources={
            **SOURCES,
            "tests/integration/test_t1.py": 'TABLES = ("notes",)\nQ = f"TRUNCATE {\', \'.join(TABLES)}"\n',
            "tests/integration/test_t2.py": (
                'async def test_a(conn, table):\n    await conn.execute(f"SELECT 1 FROM {table}")\n'
            ),
        },
    )
    assert s.table_reasons({"notes"}, tree) == {
        "tests/integration/test_t1.py": "names table notes",
        "tests/integration/test_t2.py": "names table notes",
    }


# ---------------------------------------------------------------- B13d on the real repository
def _real_tree() -> s.Tree:
    sources = {
        str(p.relative_to(s.ROOT)): p.read_text(encoding="utf-8")
        for folder in ("app", "tools", "migrations")
        for p in (s.ROOT / folder).rglob("*.py")
        if "__pycache__" not in p.parts
    }
    return s.Tree(imports={}, slow={}, perf=(), sources=sources)


def test_every_created_table_is_named_by_code() -> None:
    """D1: a table no code names would select only the migration tests; a migration that adds one must add the
    code that uses it (or this test says which)."""
    tree = _real_tree()
    known = s.known_tables(tree)
    owners = s.table_owners(known, tree)
    named = set().union(*(tables for tables in owners.values() if tables != known))  # review M7
    assert known - named == set()
    assert known >= s.BID_TABLES | s.NOT_TIMED.keys()


def test_bid_tables_hold_what_the_perf_paths_name() -> None:
    """Review M1: every table the code a perf path imports names is in `BID_TABLES` or, with a reason, in
    `NOT_TIMED`. A new table there fails here until someone decides."""
    import grimp

    graph = grimp.build_graph("app", cache_dir=None)
    imports = {m: frozenset(graph.find_modules_directly_imported_by(m)) for m in graph.modules}
    tree = _real_tree()
    starts = {s.module_of(p) for p in tree.sources if s._matches(p, s.PERF_PATHS)}
    reach = set().union(*(s._closure(m, imports) for m in starts if m is not None))
    code = {path: tree.sources[path] for m in reach if (path := s.path_of(m, tree)) in tree.sources}
    migrations = s._migration_sources(tree)
    known = s.known_tables(tree)
    sub = s.Tree(imports={}, slow={}, perf=(), sources={**code, **migrations})
    named = set().union(*s.table_owners(known, sub).values())
    assert named - s.BID_TABLES - s.NOT_TIMED.keys() == set()


def test_every_applied_migration_reads() -> None:
    """The reading holds on the real migrations: each names a table, and nothing it computes is unread; only
    0001's schema and database grants reach past its tables."""
    tree = _real_tree()
    known = s.known_tables(tree)
    for path, source in s._migration_sources(tree).items():
        read = s.migration_tables(source, known)
        assert read.tables, path
        if path.endswith("0001_initial.py"):
            assert read.unread and all("SCHEMA" in u or "EXECUTE format" in u for u in read.unread), (
                read.unread
            )
        else:
            assert read.unread == (), path
    links, _ = s.trigger_links(tree)
    assert {"bids", "ledger_entries"} <= links["feature_flags"]  # require_feature_flag() (0002, 0004)


def test_migration_tests_exist() -> None:
    for test in s.MIGRATION_TESTS:
        assert (s.ROOT / test).is_file(), test


# ---------------------------------------------------------------- B13d: added, not applied
def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def test_added_paths_and_renames(tmp_path: Path) -> None:
    """An edited and a renamed migration are applied (the old path shows as changed); a new one is added."""
    versions = tmp_path / "migrations" / "versions"
    versions.mkdir(parents=True)
    for name in ("0001_a.py", "0002_b.py"):
        (versions / name).write_text(f"# {name}\n" * 20)
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "switch", "-q", "-c", "task")
    (versions / "0001_a.py").write_text("# edited\n")
    _git(tmp_path, "mv", "migrations/versions/0002_b.py", "migrations/versions/0002_c.py")
    (versions / "0003_new.py").write_text("# new\n")
    changed = s.changed_paths(cwd=tmp_path)
    added = s.added_paths(cwd=tmp_path)
    assert changed == [
        "migrations/versions/0001_a.py",
        "migrations/versions/0002_b.py",
        "migrations/versions/0002_c.py",
        "migrations/versions/0003_new.py",
    ]
    assert added == ["migrations/versions/0002_c.py", "migrations/versions/0003_new.py"]
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "task")
    assert s.added_paths(diff="main..task", cwd=tmp_path) == added
    chosen = s.select(changed, TREE, added=added)
    assert [why.split(":")[0] for why in chosen.full] == [
        "migrations/versions/0001_a.py",
        "migrations/versions/0002_b.py",
        "migrations/versions/0002_c.py",  # added, but not in the fake tree's sources
        "migrations/versions/0003_new.py",
    ]


# ---------------------------------------------------------------- B13e: a helper's change, by symbol
# Its own small tree: helpers that use each other (by name, as a module, inside a function), `tools/` code,
# a conftest that imports fixtures and one that defines them (one autouse), and the tests that use them.
B13E_SOURCES = {
    "tests/conftest.py": (
        "from tests._api import api\nfrom tests._db import app_engine, clean_db, paid_flags_on\n"
    ),
    "tests/_db.py": '''"""Fixtures."""
import pytest

from tests._other import helper

_PG: list[str] = []
DATA_TABLES = ("users", "wallets")


def pg_url():
    _PG.append("url")
    return "url"


def postgres_log():
    return _PG[0]


async def admin_truncate(url):
    await helper(f"TRUNCATE {', '.join(DATA_TABLES)}")


@pytest.fixture
async def clean_db(db_urls):
    await admin_truncate(db_urls)
    yield db_urls


@pytest.fixture
async def app_engine(clean_db):
    yield 1


async def set_test_flags(urls, **flags):
    from tools.dev_flags import set_flags

    await set_flags(urls, flags)


@pytest.fixture
async def paid_flags_on(clean_db):
    await set_test_flags(clean_db, PAID=True)
    return clean_db


async def insert_user(conn):
    await conn.execute("INSERT INTO users (id) VALUES (1)")
''',
    "tests/_other.py": "async def helper(sql):\n    return sql\n",
    "tests/_api.py": """import pytest

from tests._db import insert_user


@pytest.fixture
async def api(app_engine):
    yield ApiRig()


class ApiRig:
    async def login(self):
        return await insert_user(None)


def api_settings():
    return {}
""",
    "tests/_bidders.py": """from tests import _engine
from tests._api import ApiRig


async def live_drop(api):
    return 1


async def post_bid(api, drop_id):
    return await api.client.post(f"/v1/drops/{drop_id}/bids")


async def wait_closed():
    await _engine.wait_until(1)
""",
    "tests/_engine.py": """TIMEOUT = 5


async def wait_until(x):
    return x < TIMEOUT


def start():
    return "/v1/health"
""",
    "tools/__init__.py": "",
    "tools/dev_flags.py": """FLAG_KEYS = ("PAID",)


async def set_flags(engine, flags, env="dev"):
    assert set(flags) <= set(FLAG_KEYS)


if __name__ == "__main__":
    print(FLAG_KEYS)
""",
    "tools/seed.py": (
        "from tools.dev_flags import set_flags\n\n\nasync def seed(e):\n    await set_flags(e, {})\n"
    ),
    "tests/ingress/conftest.py": (
        "import pytest\n\nfrom tests._engine import start\n\n\n"
        "@pytest.fixture\ndef edge():\n    return start()\n"
    ),
    "tests/smoke/conftest.py": (
        "import pytest\n\nfrom tests._db import postgres_log\n\n\n@pytest.fixture(autouse=True)\n"
        'def log_check():\n    yield\n    assert postgres_log() == ""\n'
    ),
    "app/modules/health/router.py": (
        'from fastapi import APIRouter\nrouter = APIRouter()\n\n@router.get("/health")\n'
        "async def health() -> None: ...\n"
    ),
    "tests/integration/test_users.py": (
        "from tests._db import insert_user\n\n\nasync def test_a(conn):\n    await insert_user(conn)\n"
    ),
    "tests/integration/test_engine.py": "async def test_a(app_engine):\n    pass\n",
    "tests/integration/test_paid.py": (
        'import pytest\n\n\n@pytest.mark.usefixtures("paid_flags_on")\nasync def test_a(conn):\n    pass\n'
    ),
    "tests/integration/test_flag_keys.py": (
        "from tools.dev_flags import FLAG_KEYS\n\n\ndef test_a():\n    assert FLAG_KEYS\n"
    ),
    "tests/integration/test_seeded.py": (
        "from tools.seed import seed\n\n\nasync def test_a(conn):\n    await seed(conn)\n"
    ),
    "tests/integration/test_bid_http.py": (
        "from tests._bidders import post_bid\n\n\nasync def test_a(api):\n    await post_bid(api, 1)\n"
    ),
    "tests/integration/test_close.py": (
        "from tests._bidders import wait_closed\n\n\nasync def test_a():\n    await wait_closed()\n"
    ),
    "tests/integration/test_settings.py": (
        "from tests._api import api_settings\n\n\ndef test_a():\n    assert api_settings() == {}\n"
    ),
    "tests/integration/test_alias.py": "from tests import _engine\n\n\ndef test_a():\n    _engine.start()\n",
    "tests/integration/test_bare.py": "from tests import _engine\n\n\ndef test_a():\n    run(_engine)\n",
    "tests/integration/test_star.py": "from tests._engine import *\n\n\ndef test_a():\n    start()\n",
    "tests/ingress/test_edge.py": "def test_a(edge):\n    assert edge\n",
    "tests/smoke/test_smoke.py": "def test_a():\n    pass\n",
}
B13E_IMPORTS: Mapping[str, frozenset[str]] = {
    name: frozenset(deps)
    for name, deps in {
        "tests._db": {"tests._other"},
        "tests._other": set(),
        "tests._api": {"tests._db"},
        "tests._bidders": {"tests._api", "tests._engine"},
        "tests._engine": set(),
        "tests.conftest": {"tests._api", "tests._db"},
        "tests.ingress.conftest": {"tests._engine"},
        "tests.smoke.conftest": {"tests._db"},
        "tools.dev_flags": set(),
        "tools.seed": {"tools.dev_flags"},
        "tests.integration.test_users": {"tests._db"},
        "tests.integration.test_engine": set(),
        "tests.integration.test_paid": set(),
        "tests.integration.test_flag_keys": {"tools.dev_flags"},
        "tests.integration.test_seeded": {"tools.seed"},
        "tests.integration.test_bid_http": {"tests._bidders"},
        "tests.integration.test_close": {"tests._bidders"},
        "tests.integration.test_settings": {"tests._api"},
        "tests.integration.test_alias": {"tests._engine"},
        "tests.integration.test_bare": {"tests._engine"},
        "tests.integration.test_star": {"tests._engine"},
        "tests.ingress.test_edge": set(),
        "tests.smoke.test_smoke": set(),
    }.items()
}
B13E_TREE = s.Tree(
    imports=B13E_IMPORTS,
    slow={path: 1 for path in B13E_SOURCES if path.rpartition("/")[2].startswith("test_")},
    perf=(),
    sources=B13E_SOURCES,
)


def edited(path: str, old: str, new: str, *, tree: s.Tree = B13E_TREE) -> s.Selection:
    """`path` changed: its base had `old` where the head has `new`."""
    after = tree.sources[path]
    assert after.count(new) == 1, new
    return s.select([path], tree, edits={path: s.Edit(before=after.replace(new, old), after=after)})


def test_helper_function_selects_its_users_only() -> None:
    """Criterion 1: `insert_user` changed: the test that imports it, and the tests that ask for `api` (its rig
    calls it); not the other importers of `tests/_db.py` or `tests/_api.py`."""
    chosen = edited("tests/_db.py", "VALUES (2)", "VALUES (1)")
    assert chosen.files == {
        "tests/integration/test_users.py": ["tests/_db.py: imports tests._db.insert_user (changed)"],
        "tests/integration/test_bid_http.py": [
            "tests/_db.py: asks for fixture api (tests/conftest.py) → tests._api.api → tests._api.ApiRig → "
            "tests._db.insert_user (changed)"
        ],
    }


def test_helper_symbol_through_another_helper() -> None:
    """Criterion 1: `_engine.wait_until` reaches `_bidders.wait_closed` (`from tests import _engine`, read by
    attribute); a bare module name or a star import counts for the module as a whole."""
    chosen = edited("tests/_engine.py", "return x <= TIMEOUT", "return x < TIMEOUT")
    assert chosen.files == {
        "tests/integration/test_close.py": [
            "tests/_engine.py: imports tests._bidders.wait_closed → tests._engine.wait_until (changed)"
        ],
        "tests/integration/test_bare.py": ["tests/_engine.py: imports tests._engine, the module as a whole"],
        "tests/integration/test_star.py": ["tests/_engine.py: imports tests._engine, the module as a whole"],
    }


def test_inline_conftest_fixture_reaches_its_tests() -> None:
    """Criterion 1 and BACKLOG §4 (the conftest half): `_engine.start` reaches the ingress test through the
    fixture its folder's conftest defines inline, and the test that reads it by attribute."""
    chosen = edited("tests/_engine.py", 'return "/v1/health/"', 'return "/v1/health"')
    assert chosen.files["tests/ingress/test_edge.py"] == [
        "tests/_engine.py: asks for fixture edge (tests/ingress/conftest.py) → tests.ingress.conftest.edge → "
        "tests._engine.start (changed)"
    ]
    assert chosen.files["tests/integration/test_alias.py"] == [
        "tests/_engine.py: imports tests._engine.start (changed)"
    ]
    assert "tests/integration/test_close.py" not in chosen.files


def test_helper_constant_selects_the_users_of_its_readers() -> None:
    """Criterion 1: a module-level constant counts through the functions that read it."""
    chosen = edited("tests/_engine.py", "TIMEOUT = 4", "TIMEOUT = 5")
    assert chosen.files["tests/integration/test_close.py"] == [
        "tests/_engine.py: imports tests._bidders.wait_closed → tests._engine.wait_until → "
        "tests._engine.TIMEOUT (changed)"
    ]
    assert "tests/ingress/test_edge.py" not in chosen.files  # `start` doesn't read it


def test_helper_change_outside_any_symbol_reaches_every_importer() -> None:
    """Criterion 1: a top-level statement that binds no name: every user of the file and every importer, as
    before B13e, with the reason."""
    path = "tools/dev_flags.py"
    chosen = edited(path, "    print(FLAG_KEYS, env)", "    print(FLAG_KEYS)")
    assert chosen.files["tests/integration/test_flag_keys.py"] == [
        f"{path}: a top-level statement outside any symbol changed, every user: imports "
        "tools.dev_flags.FLAG_KEYS (changed)",
        f"{path}: a top-level statement outside any symbol changed, every importer: imports tools.dev_flags",
    ]
    assert {"tests/integration/test_seeded.py", "tests/integration/test_paid.py"} <= set(chosen.files)


def test_deleted_or_new_helper_reaches_every_importer() -> None:
    """Criterion 1: a deleted helper (its importers would fail) and a new one count whole."""
    path = "tests/_engine.py"
    sources = {k: v for k, v in B13E_SOURCES.items() if k != path}
    tree = s.Tree(imports=B13E_IMPORTS, slow=B13E_TREE.slow, perf=(), sources=sources)
    gone = s.select([path], tree, edits={path: s.Edit(before=B13E_SOURCES[path], after=None)})
    assert gone.files["tests/integration/test_alias.py"][0] == (
        "tests/_engine.py: deleted, every user: imports tests._engine (changed)"
    )
    assert (
        gone.files["tests/integration/test_bare.py"][0]
        == "tests/_engine.py: deleted, every user: imports tests._engine (changed)"
    )
    assert {"tests/integration/test_close.py", "tests/ingress/test_edge.py"} <= set(gone.files)
    new = s.select([path], B13E_TREE, edits={path: s.Edit(before=None, after=B13E_SOURCES[path])})
    assert new.files["tests/integration/test_star.py"][0].startswith(
        "tests/_engine.py: a new file, every user:"
    )


def test_decorator_change_counts() -> None:
    chosen = edited(
        "tests/_db.py",
        '@pytest.fixture(scope="module")\nasync def app_engine',
        "@pytest.fixture\nasync def app_engine",
    )
    assert set(chosen.files) == {"tests/integration/test_engine.py", "tests/integration/test_bid_http.py"}


def test_comment_or_docstring_only_change_selects_nothing() -> None:
    """D1: comments, blank lines, docstrings and moved code aren't code: no slow test, and it says so."""
    path = "tests/_engine.py"
    after = B13E_SOURCES[path]
    before = '"""The engine helpers."""\n# a comment\n' + after.replace(
        "def start():\n", 'def start():\n    """Start it."""\n\n'
    ).replace('    return "/v1/health"\n', '    return "/v1/health"  # the route\n')
    moved = after.replace("TIMEOUT = 5\n", "") + "\n\nTIMEOUT = 5\n"
    for base in (before, moved):
        chosen = s.select([path], B13E_TREE, edits={path: s.Edit(before=base, after=after)})
        assert chosen.files == {}
        assert chosen.nothing == [path]
        assert chosen.notes == [f"{path}: no code change (comments, blank lines, docstrings or moved code)"]


def test_import_line_selects_the_readers_of_its_names() -> None:
    """D1: an import counts for the names it binds: `insert_user` from elsewhere reaches `ApiRig`, `api`."""
    chosen = edited(
        "tests/_api.py", "from tests._other import insert_user", "from tests._db import insert_user"
    )
    assert chosen.files == {
        "tests/integration/test_bid_http.py": [
            "tests/_api.py: asks for fixture api (tests/conftest.py) → tests._api.api → tests._api.ApiRig → "
            "tests._api.insert_user (changed)"
        ]
    }  # not test_settings: `api_settings` reads none of it


def test_usefixtures_and_autouse_count() -> None:
    """Lead risk 1: a fixture named in `usefixtures("…")`, and a conftest's autouse fixture, are uses."""
    paid = edited(
        "tests/_db.py", "    await set_flags(urls, dict(flags))", "    await set_flags(urls, flags)"
    )
    assert paid.files["tests/integration/test_paid.py"] == [
        "tests/_db.py: asks for fixture paid_flags_on (tests/conftest.py) → tests._db.paid_flags_on → "
        "tests._db.set_test_flags (changed)"
    ]
    log = edited("tests/_db.py", "    return _PG[-1]", "    return _PG[0]")
    assert log.files == {
        "tests/smoke/test_smoke.py": [
            "tests/_db.py: autouse fixture log_check (tests/smoke/conftest.py) → "
            "tests.smoke.conftest.log_check → tests._db.postgres_log (changed)"
        ]
    }


def test_fixture_parameters_link_fixtures() -> None:
    """Lead risk 4: `app_engine` asks for `clean_db` only by its parameter (pytest links them by name)."""
    chosen = edited(
        "tests/_db.py",
        "    await admin_truncate(db_urls)\n    yield 1",
        "    await admin_truncate(db_urls)\n    yield db_urls",
    )
    assert chosen.files["tests/integration/test_engine.py"] == [
        "tests/_db.py: asks for fixture app_engine (tests/conftest.py) → tests._db.app_engine → "
        "tests._db.clean_db (changed)"
    ]
    assert "tests/integration/test_users.py" not in chosen.files


def test_module_state_writer_reaches_its_readers() -> None:
    """Lead risk 5: `pg_url` fills `_PG`, which `postgres_log` reads: a change to the writer counts for the
    state, so for its readers."""
    assert s.changed_symbols(
        "tests._db",
        s.Edit(
            before=B13E_SOURCES["tests/_db.py"].replace('_PG.append("url")', '_PG.append("u")'),
            after=B13E_SOURCES["tests/_db.py"],
        ),
    ) == (frozenset({"pg_url", "_PG"}), "")
    chosen = edited("tests/_db.py", '_PG.append("u")', '_PG.append("url")')
    assert chosen.files == {
        "tests/smoke/test_smoke.py": [
            "tests/_db.py: autouse fixture log_check (tests/smoke/conftest.py) → "
            "tests.smoke.conftest.log_check → tests._db.postgres_log → tests._db._PG (changed)"
        ]
    }


def test_function_local_import_selects_the_function_users() -> None:
    """Criterion 2: `tools/dev_flags.py`'s `set_flags`, imported inside `set_test_flags`: the tests on that
    function and the fixture built on it, and `tools/seed.py`'s users; not every importer of `tests/_db.py`,
    nor the test that imports only `FLAG_KEYS`."""
    path = "tools/dev_flags.py"
    chosen = edited(path, "    assert set(flags) < set(FLAG_KEYS)", "    assert set(flags) <= set(FLAG_KEYS)")
    assert set(chosen.files) == {"tests/integration/test_paid.py", "tests/integration/test_seeded.py"}
    assert chosen.files["tests/integration/test_paid.py"] == [
        f"{path}: asks for fixture paid_flags_on (tests/conftest.py) → tests._db.paid_flags_on → "
        "tests._db.set_test_flags → tools.dev_flags.set_flags (changed)"
    ]
    assert chosen.files["tests/integration/test_seeded.py"] == [
        f"{path}: imports tools.seed.seed → tools.dev_flags.set_flags (changed)"
    ]
    keys = edited(path, 'FLAG_KEYS = ("PAID", "TOPUP")', 'FLAG_KEYS = ("PAID",)')
    assert set(keys.files) == {
        "tests/integration/test_flag_keys.py",
        "tests/integration/test_paid.py",
        "tests/integration/test_seeded.py",
    }


def test_a_process_a_helper_starts_counts() -> None:
    """A helper that starts `tools/` code as a process (`"tools.mock:app"` for uvicorn) reads it: no import
    shows it (`tests/_stack.py`, `tests/_processes.py` and `tools.telebirr_mock_server`)."""
    sources = {
        **B13E_SOURCES,
        "tools/mock.py": "def create():\n    return 1\n\n\napp = create()\n\n\ndef other():\n    return 2\n",
        "tests/_stack.py": 'def start():\n    return ["uvicorn", "tools.mock:app"]\n',
        "tests/integration/test_stack.py": "from tests._stack import start\n\n\ndef test_a():\n    start()\n",
    }
    tree = s.Tree(
        imports=B13E_IMPORTS,
        slow={**B13E_TREE.slow, "tests/integration/test_stack.py": 1},
        perf=(),
        sources=sources,
    )
    path = "tools/mock.py"
    after = sources[path]
    changed = s.select(
        [path], tree, edits={path: s.Edit(before=after.replace("return 1", "return 0"), after=after)}
    )
    assert changed.files == {
        "tests/integration/test_stack.py": [
            f"{path}: imports tests._stack.start → tools.mock.app → tools.mock.create (changed)"
        ]
    }
    other = s.select(
        [path], tree, edits={path: s.Edit(before=after.replace("return 2", "return 3"), after=after)}
    )
    assert other.files == {}


def test_without_an_edit_a_helper_keeps_file_reach() -> None:
    """`select` without `edits` (or a path not in them) reads the file whole, as before B13e."""
    chosen = s.select(["tests/_api.py"], B13E_TREE)
    assert chosen.files["tests/integration/test_settings.py"] == ["tests/_api.py: imports tests._api"]
    assert chosen.files["tests/integration/test_close.py"] == ["tests/_api.py: through tests._bidders"]


def test_changed_symbols_reads_the_code_not_the_text() -> None:
    before = "import a\nfrom b import c, d\n\n\n@deco\ndef f():\n    '''Doc.'''\n    return c\n\nX = 1\n"
    assert s.changed_symbols("tests._x", s.Edit(before, before.replace("'''Doc.'''", "'''Other.'''"))) == (
        frozenset(),
        "",
    )
    assert s.changed_symbols("tests._x", s.Edit(before, before.replace("c, d", "c, e"))) == (
        frozenset({"d", "e"}),
        "",
    )
    assert s.changed_symbols("tests._x", s.Edit(before, before.replace("@deco", "@other"))) == (
        frozenset({"f"}),
        "",
    )
    assert s.changed_symbols("tests._x", s.Edit(before, before + "run()\n")) == (
        None,
        "a top-level statement outside any symbol changed",
    )
    assert s.changed_symbols("tests._x", s.Edit(before, "def (")) == (None, "it doesn't parse")


def test_route_rule_through_an_inline_conftest_fixture() -> None:
    """BACKLOG §4 (the conftest half): the route rule reads a conftest's inline fixture and what it calls."""
    path = "app/modules/health/router.py"
    tree = s.Tree(
        imports={**B13E_IMPORTS, "app.modules.health.router": frozenset()},
        slow=B13E_TREE.slow,
        perf=(),
        sources=B13E_SOURCES,
    )
    chosen = s.select([path], tree)
    assert chosen.files["tests/ingress/test_edge.py"] == [
        f"{path}: calls /v1/health through tests.ingress.conftest.edge"
    ]
    assert chosen.files["tests/integration/test_alias.py"] == [
        f"{path}: calls /v1/health through tests._engine.start"
    ]
    assert chosen.files["tests/integration/test_bare.py"] == [
        f"{path}: calls /v1/health through tests._engine"
    ]


def test_edits_of_reads_both_versions(tmp_path: Path) -> None:
    """`edits_of`: a changed helper's or `tools/` file's source at the merge base and in the working tree, or
    both ends of a range; a file that isn't there is None. Other paths aren't read."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "tools").mkdir()
    (tmp_path / "tests" / "_a.py").write_text("A = 1\n")
    (tmp_path / "tools" / "gone.py").write_text("G = 1\n")
    (tmp_path / "tests" / "test_x.py").write_text("X = 1\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "switch", "-q", "-c", "task")
    (tmp_path / "tests" / "_a.py").write_text("A = 2\n")
    (tmp_path / "tools" / "gone.py").unlink()
    (tmp_path / "tools" / "new.py").write_text("N = 1\n")
    paths = ["tests/_a.py", "tests/test_x.py", "tools/gone.py", "tools/new.py", "docs/x.md"]
    assert s.edits_of(paths, cwd=tmp_path) == {
        "tests/_a.py": s.Edit("A = 1\n", "A = 2\n"),
        "tools/gone.py": s.Edit("G = 1\n", None),
        "tools/new.py": s.Edit(None, "N = 1\n"),
    }
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "task")
    assert s.edits_of(paths, diff="main..task", cwd=tmp_path) == s.edits_of(paths, cwd=tmp_path)


def test_docstring_states_the_symbol_rule() -> None:
    """Criterion 6."""
    text = " ".join((s.__doc__ or "").split()).lower()
    assert "by symbol" in text
    assert "a change outside any symbol" in text
    assert "no code change" in text


# ---------------------------------------------------------------- B13e: the review's findings
def tiny(sources: Mapping[str, str]) -> s.Tree:
    """A tree of just `sources`; every `test_*.py` in it is a slow test file of one test."""
    slow = {path: 1 for path in sources if path.rpartition("/")[2].startswith("test_")}
    return s.Tree(imports={}, slow=slow, perf=(), sources=sources)


def changed(tree: s.Tree, path: str, before: str) -> s.Selection:
    return s.select([path], tree, edits={path: s.Edit(before=before, after=tree.sources[path])})


SINK = """from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()


class Sms(BaseModel):
    text: str
    locale: str = "am"


@app.post("/messages")
async def receive(sms: Sms) -> None:
    return None


def listed():
    return []


@app.get("/messages")
async def list_messages() -> list[str]:
    return listed()
"""


def test_a_decorated_handler_reaches_the_users_of_its_app() -> None:
    """Review M1: `@app.post(…)` registers `receive` on `app`; a change to `Sms` reaches `receive`, so `app`,
    so the helper that serves it (`tools/sms_sink.py`, `tests/_notify.py`)."""
    tree = tiny(
        {
            "tools/sink.py": SINK,
            "tests/_notify.py": "import tools.sink as sink\n\n\ndef sink_sms():\n    return sink.app\n",
            "tests/integration/test_sms.py": "from tests._notify import sink_sms\n",
            "tests/integration/test_other.py": "from tools.sink import Sms\n",
        }
    )
    chosen = changed(tree, "tools/sink.py", SINK.replace('locale: str = "am"', 'locale: str = "en"'))
    assert chosen.files["tests/integration/test_sms.py"] == [
        "tools/sink.py: imports tests._notify.sink_sms → tools.sink.app → tools.sink.receive → "
        "tools.sink.Sms "
        "(changed)"
    ]
    assert "tests/integration/test_other.py" in chosen.files
    get = changed(tree, "tools/sink.py", SINK.replace("return []", "return [1]"))  # re-review n1: `@app.get`
    assert get.files["tests/integration/test_sms.py"] == [
        "tools/sink.py: imports tests._notify.sink_sms → tools.sink.app → tools.sink.list_messages → "
        "tools.sink.listed (changed)"
    ]


def test_future_import_counts_whole() -> None:
    """Review m1: `from __future__ import annotations` is how the whole file compiles."""
    after = "from __future__ import annotations\n\nX = 1\n"
    assert s.changed_symbols("tests._x", s.Edit("X = 1\n", after)) == (
        None,
        "a top-level statement outside any symbol changed",
    )


def test_a_name_bound_inside_a_top_level_block_links() -> None:
    """Review m2: `try: from tests._x import foo` binds a top-level name a function reads."""
    tree = tiny(
        {
            "tests/_x.py": "def foo():\n    return 1\n",
            "tests/_y.py": (
                "try:\n    from tests._x import foo\nexcept ImportError:\n    foo = None\n\n\n"
                "def bar():\n    return foo()\n"
            ),
            "tests/integration/test_bar.py": "from tests._y import bar\n",
        }
    )
    chosen = changed(tree, "tests/_x.py", "def foo():\n    return 2\n")
    assert chosen.files == {
        "tests/integration/test_bar.py": [
            "tests/_x.py: imports tests._y.bar → tests._y.foo → tests._x.foo (changed)"
        ]
    }


def test_a_script_run_by_its_path_counts() -> None:
    """Review m3: `ROOT / "tools" / "verify.py"` run as a process reads that file as a whole."""
    tree = tiny(
        {
            "tools/verify.py": "def main():\n    return 0\n",
            "tests/_log.py": 'VERIFY = ROOT / "tools" / "verify.py"\n\n\ndef run():\n    return VERIFY\n',
            "tests/integration/test_log.py": "from tests._log import run\n",
        }
    )
    chosen = changed(tree, "tools/verify.py", "def main():\n    return 1\n")
    assert chosen.files == {
        "tests/integration/test_log.py": [
            "tools/verify.py: imports tests._log.run → tests._log.VERIFY → tools.verify.main (changed)"
        ]
    }
    assert s._string_names("tools/verify.py", frozenset({"tools.verify"})) == {("tools.verify", "*")}
    assert s._string_names("tools.verify.main", frozenset({"tools.verify"})) == {("tools.verify", "main")}
    assert s._string_names("tools.verify:main", frozenset({"tools.verify"})) == {("tools.verify", "main")}


def test_pytest_mechanisms_the_walk_reads() -> None:
    """Review NITs: a folder conftest's hook; a helper class's fixture methods; a fixture imported under its
    `name=`; a `usefixtures` mark a helper holds; a module alias bound twice."""
    tree = tiny(
        {
            "tests/_h.py": (
                "import pytest\n\n\ndef helper():\n    return 1\n\n\n"
                "@pytest.fixture(name='rig')\ndef _rig():\n"
                "    return helper()\n\n\nMARK = pytest.mark.usefixtures('rig')\n\n\nclass Base:\n"
                "    @pytest.fixture\n    def setup(self, rig):\n        return rig\n"
            ),
            "tests/_other.py": "def start():\n    return 2\n",
            "tests/_two.py": (
                "def a(flag):\n    if flag:\n        from tests import _h as h\n    else:\n"
                "        from tests import _other as h\n    return h.helper() + h.start()\n"
            ),
            "tests/hooked/conftest.py": (
                "from tests._h import helper\n\n\ndef pytest_runtest_setup(item):\n    helper()\n"
            ),
            "tests/hooked/test_hooked.py": "def test_a():\n    pass\n",
            "tests/named/conftest.py": "from tests._h import _rig\n",
            "tests/named/test_named.py": "def test_a(rig):\n    pass\n",
            "tests/integration/test_marked.py": (
                "from tests._h import MARK\n\n\n@MARK\ndef test_a():\n    pass\n"
            ),
            "tests/integration/test_class.py": (
                "from tests._h import Base\n\n\nclass TestA(Base):\n    pass\n"
            ),
            "tests/integration/test_two.py": "from tests._two import a\n",
            "tests/integration/test_none.py": "def test_a():\n    pass\n",
        }
    )
    after = tree.sources["tests/_h.py"]
    chosen = changed(tree, "tests/_h.py", after.replace("return 1", "return 0"))
    assert set(chosen.files) == {
        "tests/hooked/test_hooked.py",
        "tests/named/test_named.py",
        "tests/integration/test_marked.py",
        "tests/integration/test_class.py",
        "tests/integration/test_two.py",
    }
    assert chosen.files["tests/hooked/test_hooked.py"] == [
        "tests/_h.py: hook pytest_runtest_setup (tests/hooked/conftest.py) → "
        "tests.hooked.conftest.pytest_runtest_setup → tests._h.helper (changed)"
    ]
    assert chosen.files["tests/named/test_named.py"] == [
        "tests/_h.py: asks for fixture rig (tests/named/conftest.py) → tests._h._rig → "
        "tests._h.helper (changed)"
    ]
    other = changed(tree, "tests/_other.py", "def start():\n    return 3\n")
    assert set(other.files) == {"tests/integration/test_two.py"}  # `h` is either module: both count


def test_a_deleted_helper_imported_as_a_module_counts() -> None:
    """Review NIT: `import tests._x as x` in a helper; `tests/_x.py` deleted: its users count."""
    tree = tiny(
        {
            "tests/_y.py": "import tests._x as x\n\n\ndef bar():\n    return x\n",
            "tests/integration/test_bar.py": "from tests._y import bar\n",
        }
    )
    path = "tests/_x.py"
    chosen = s.select([path], tree, edits={path: s.Edit(before="def foo():\n    return 1\n", after=None)})
    assert chosen.files == {
        "tests/integration/test_bar.py": [
            "tests/_x.py: deleted, every user: imports tests._y.bar → tests._x (changed)"
        ]
    }


def test_moved_decorated_definitions_and_a_read_docstring_are_code() -> None:
    """Review NITs: decorated definitions in another order register in another order; a module that reads its
    own `__doc__` (a usage text) changes with it."""
    first = 'app = App()\n\n\n@app.get("/a")\ndef a():\n    pass\n\n\n@app.get("/{x}")\ndef b():\n    pass\n'
    swapped = (
        'app = App()\n\n\n@app.get("/{x}")\ndef b():\n    pass\n\n\n@app.get("/a")\ndef a():\n    pass\n'
    )
    fixtures = "@pytest.fixture\ndef a():\n    pass\n\n\n@dataclass\nclass B:\n    x: int\n"
    moved = "@dataclass\nclass B:\n    x: int\n\n\n@pytest.fixture\ndef a():\n    pass\n"
    assert s.changed_symbols("tests._x", s.Edit(fixtures, moved)) == (frozenset(), "")  # re-review n2
    assert s.changed_symbols("tools.x", s.Edit(first, swapped)) == (frozenset({"a", "b", "app"}), "")
    assert s.changed_symbols("tools.x", s.Edit(first, first + "\n\ndef c():\n    pass\n")) == (
        frozenset({"c"}),
        "",
    )
    usage = '"""Usage: x."""\n\n\ndef main():\n    print(__doc__)\n'
    assert s.changed_symbols("tools.x", s.Edit(usage, usage.replace("Usage: x.", "Usage: y.")))[0] is None
    plain = '"""About x."""\n\n\ndef main():\n    pass\n'
    assert s.changed_symbols("tools.x", s.Edit(plain, plain.replace("x.", "y."))) == (frozenset(), "")


# ---------------------------------------------------------------- B13f: a helper's tables, `DATA_TABLES`
# B13e's tree with migrations, a cleanup that also deletes a reseeded table, a helper naming a table through
# its file's constant (and through names that only look like it), and the tests that name tables.
B13F_MIGRATION = """from alembic import op

TABLES = ("users", "wallets", "notes", "feature_flags", "deployment", "notification_cursor")


def upgrade() -> None:
    for table in TABLES:
        op.execute(f"CREATE TABLE {table} (id int)")
"""
B13F_TRUNCATE = "    await helper(f\"TRUNCATE {', '.join(DATA_TABLES)}\")\n"
B13F_SOURCES = {
    **B13E_SOURCES,
    "tests/_db.py": B13E_SOURCES["tests/_db.py"].replace(
        B13F_TRUNCATE, B13F_TRUNCATE + '    await helper("DELETE FROM feature_flags")\n'
    ),
    "migrations/versions/0001_initial.py": B13F_MIGRATION,
    "tests/_counts.py": """NOTES = "notes"
FILTER = "WHERE id = :id"


async def count_notes(conn):
    return await conn.execute(f"SELECT count(*) FROM {NOTES}")


async def count_given(conn, NOTES):
    return await conn.execute(f"SELECT count(*) FROM {NOTES}")


async def count_local(conn):
    NOTES = conn.table
    return await conn.execute(f"SELECT count(*) FROM {NOTES}")


async def one(conn):
    return await conn.execute(f"SELECT 1 {FILTER}")
""",
    "tests/integration/test_notes.py": (
        "from tests._counts import count_notes\n\n\nasync def test_a(conn):\n    await count_notes(conn)\n"
    ),
    "tests/integration/test_shadow.py": (
        "from tests._counts import count_given, count_local\n\n\nasync def test_a(conn):\n"
        '    await count_given(conn, "x")\n    await count_local(conn)\n'
    ),
    "tests/integration/test_one.py": (
        "from tests._counts import one\n\n\nasync def test_a(conn):\n    await one(conn)\n"
    ),
    "tests/integration/test_db_roles.py": "async def test_a(app_engine):\n    pass\n",
    "tests/integration/test_wallets.py": (
        'async def test_a(conn):\n    await conn.execute("SELECT balance FROM wallets")\n'
    ),
    "tests/integration/test_truncates.py": (
        'async def test_a(conn):\n    await conn.execute("TRUNCATE notes")\n'
    ),
}
B13F_TREE = s.Tree(
    imports={
        **B13E_IMPORTS,
        "tests._counts": frozenset(),
        "tests.integration.test_notes": frozenset({"tests._counts"}),
        "tests.integration.test_shadow": frozenset({"tests._counts"}),
        "tests.integration.test_one": frozenset({"tests._counts"}),
        "tests.integration.test_db_roles": frozenset(),
        "tests.integration.test_wallets": frozenset(),
        "tests.integration.test_truncates": frozenset(),
    },
    slow={path: 1 for path in B13F_SOURCES if path.rpartition("/")[2].startswith("test_")},
    perf=(),
    sources=B13F_SOURCES,
)
CLEAN_DB_USERS = {  # the tests that ask for `clean_db`, by a fixture that does
    "tests/integration/test_db_roles.py",
    "tests/integration/test_engine.py",
    "tests/integration/test_paid.py",
    "tests/integration/test_bid_http.py",
}


def b13f_migration(table: str, tree: s.Tree = B13F_TREE) -> s.Selection:
    statement = f"ALTER TABLE {table} ADD x int"
    source = f'from alembic import op\n\n\ndef upgrade() -> None:\n    op.execute("{statement}")\n'
    with_new = s.Tree(
        imports=tree.imports, slow=tree.slow, perf=tree.perf, sources={**tree.sources, NEW: source}
    )
    return s.select([NEW], with_new, added=[NEW])


def test_helper_names_a_table_through_its_files_constant() -> None:
    """Criterion 1: `count_notes` names `notes` only through its file's `NOTES`: a new migration on `notes`
    selects its user, not the users of the file's other functions."""
    chosen = b13f_migration("notes")
    assert set(chosen.files) == {
        "tests/integration/test_db_roles.py",  # the migration test
        "tests/integration/test_notes.py",
        "tests/integration/test_truncates.py",  # its own `TRUNCATE notes`
    }
    assert chosen.files["tests/integration/test_notes.py"] == [
        f"{NEW}: names table notes through tests._counts.count_notes"
    ]


def test_a_parameter_or_local_shadows_the_files_constant() -> None:
    """A function's parameter or local binding of the constant's name is its own (`count_given`,
    `count_local`: their table can't be told, so they name none); `one`'s `FILTER` names no table."""
    read = s.symbol_graph(B13F_TREE).modules["tests._counts"]
    assert read.constants == {"NOTES": frozenset({"notes"}), "FILTER": frozenset({"WHERE id = :id"})}
    named = {
        name: s._tables_named(read.text[name], {"notes"}, whole_file=False, constants=read.constants)
        for name in ("count_notes", "count_given", "count_local", "one")
    }
    assert named == {"count_notes": "notes", "count_given": "", "count_local": "", "one": ""}
    assert "tests/integration/test_shadow.py" not in b13f_migration("notes").files


def test_module_constants_read_the_files_top_level_names() -> None:
    """Assignments at the top level, inside a top-level block too, read with the file's other names; nothing
    inside a function; a name whose value can't be told is left out."""
    source = (
        'A = "x"\nB = (A, "y")\nB += ("w",)\nif FLAG:\n    C = "z"\ntry:\n    D = "a"\nexcept ImportError:\n'
        '    D = "b"\nfor E in ("e1", "e2"):\n    pass\nF = g()\n\n\ndef f():\n    G = "no"\n'
    )
    assert s.module_constants(source) == {
        "A": frozenset({"x"}),
        "B": frozenset({"x", "y", "w"}),
        "C": frozenset({"z"}),
        "D": frozenset({"a", "b"}),
        "E": frozenset({"e1", "e2"}),
    }


def test_a_helpers_truncate_names_no_table() -> None:
    """Criterion 2, D4 = B: `admin_truncate`'s `TRUNCATE {DATA_TABLES}` reads as both data tables with its
    file's constant, and names none, so a new migration on `wallets` runs the migration tests and the tests
    naming `wallets`, not every `clean_db` user. A test file's own `TRUNCATE` still counts (criterion 1's
    `test_truncates.py`)."""
    read = s.symbol_graph(B13F_TREE).modules["tests._db"]
    text = read.text["admin_truncate"]
    wanted = {"users", "wallets"}
    assert s._tables_named(text, wanted, whole_file=False, constants=read.constants) == "users\nwallets"
    assert s._tables_named(text, wanted, whole_file=False, constants=read.constants, truncate=False) == ""
    chosen = b13f_migration("wallets")
    assert chosen.full == []
    assert set(chosen.files) == {"tests/integration/test_db_roles.py", "tests/integration/test_wallets.py"}
    assert chosen.files["tests/integration/test_db_roles.py"] == [f"{NEW}: a migration test"]


def test_the_cleanups_reseeded_tables_still_count() -> None:
    """Criterion 2: the cleanup's literal `DELETE FROM feature_flags` still names it (B13d): a new migration
    on `feature_flags` runs every `clean_db` user."""
    chosen = b13f_migration("feature_flags")
    assert set(chosen.files) == CLEAN_DB_USERS
    assert chosen.files["tests/integration/test_engine.py"] == [
        f"{NEW}: names table feature_flags through tests._db.app_engine"
    ]


@pytest.mark.parametrize(
    ("old", "label", "namers"),
    [
        ('("users",)', "+wallets", {"tests/integration/test_wallets.py"}),
        (
            '("users", "wallets", "notes")',
            "-notes",
            {"tests/integration/test_notes.py", "tests/integration/test_truncates.py"},
        ),
        ('("wallets", "users")', "its order", set()),
    ],
)
def test_data_tables_only_change(old: str, label: str, namers: set[str]) -> None:
    """Criterion 3, D2 = B: a `DATA_TABLES`-only change (a name added; removed; moved) runs the migration
    tests and the tests naming those tables, with the reason; not the other `clean_db` users."""
    new = 'DATA_TABLES = ("users", "wallets")'
    chosen = edited("tests/_db.py", f"DATA_TABLES = {old}", new, tree=B13F_TREE)
    assert set(chosen.files) == {"tests/integration/test_db_roles.py", *namers}
    assert chosen.files["tests/integration/test_db_roles.py"] == [
        f"tests/_db.py: DATA_TABLES only ({label}): a migration test"
    ]
    for test in namers:
        assert chosen.files[test][0].startswith(f"tests/_db.py: DATA_TABLES only ({label}): names table ")
    assert chosen.notes == [
        "tests/_db.py: only DATA_TABLES changed: the migration tests, the tests naming the tables it adds or "
        "removes, and its readers but admin_truncate (B13f D2)"
    ]


def test_data_tables_with_another_symbol_keeps_symbol_reach() -> None:
    """Criterion 3: with another changed symbol of `tests/_db.py`, B13e's rule: every user of either."""
    after = B13F_TREE.sources["tests/_db.py"]
    before = after.replace('("users", "wallets")', '("users",)').replace("VALUES (1)", "VALUES (2)")
    chosen = s.select(["tests/_db.py"], B13F_TREE, edits={"tests/_db.py": s.Edit(before, after)})
    assert set(chosen.files) >= CLEAN_DB_USERS | {"tests/integration/test_users.py"}
    assert chosen.files["tests/integration/test_engine.py"] == [
        "tests/_db.py: asks for fixture app_engine (tests/conftest.py) → tests._db.app_engine → "
        "tests._db.clean_db → tests._db.admin_truncate → tests._db.DATA_TABLES (changed)"
    ]
    assert chosen.notes == []


@pytest.mark.parametrize("old", ['tuple(os.environ["T"].split())', "TABLES_FROM_SOMEWHERE"])
@pytest.mark.parametrize("at", ["base", "head"])
def test_data_tables_it_cant_read_keeps_symbol_reach(old: str, at: str) -> None:
    """Criterion 3: a value it can't tell at either end keeps B13e's rule (review n4: both ends)."""
    readable = 'DATA_TABLES = ("users", "wallets")'
    head = B13F_SOURCES["tests/_db.py"]
    base = head.replace(readable, f"DATA_TABLES = {old}")
    if at == "head":
        base, head = head, base
    tree = s.Tree(
        imports=B13F_TREE.imports,
        slow=B13F_TREE.slow,
        perf=(),
        sources={**B13F_SOURCES, "tests/_db.py": head},
    )
    chosen = s.select(["tests/_db.py"], tree, edits={"tests/_db.py": s.Edit(base, head)})
    assert set(chosen.files) >= CLEAN_DB_USERS
    assert chosen.notes == []
    assert s.data_table_names(f"DATA_TABLES = {old}\n") is None
    assert s.data_table_names(None) is None and s.data_table_names("DATA_TABLES = (") is None


def test_data_tables_other_readers_still_count() -> None:
    """Criterion 3: the walk leaves out only the cleanup: a test that reads `DATA_TABLES` itself counts."""
    reader = "tests/integration/test_tables.py"
    tree = s.Tree(
        imports={**B13F_TREE.imports, "tests.integration.test_tables": frozenset({"tests._db"})},
        slow={**B13F_TREE.slow, reader: 1},
        perf=(),
        sources={
            **B13F_SOURCES,
            reader: "from tests._db import DATA_TABLES\n\n\ndef test_a():\n    assert DATA_TABLES\n",
        },
    )
    chosen = edited(
        "tests/_db.py", 'DATA_TABLES = ("users",)', 'DATA_TABLES = ("users", "wallets")', tree=tree
    )
    assert chosen.files[reader] == [
        "tests/_db.py: DATA_TABLES only (+wallets): imports tests._db.DATA_TABLES (changed)"
    ]
    assert "tests/integration/test_engine.py" not in chosen.files


@pytest.mark.parametrize(
    ("names", "problem"),
    [
        (("users", "wallets", "notes"), None),
        (("wallets", "notes", "Users"), None),  # Postgres folds an unquoted name
        (("users", "wallets"), "a migration creates it, DATA_TABLES lacks it: notes ("),
        (("users", "wallets", "notes", "noets"), "no migration creates it: noets ("),
        (("users", "users", "wallets", "notes"), "listed twice: users"),
        (
            ("users", "wallets", "notes", "deployment"),
            "the cleanup reseeds it, so it isn't truncated: deployment",
        ),
    ],
)
def test_data_tables_check(names: tuple[str, ...], problem: str | None) -> None:
    """Criterion 4: the meta test's check (`tests/meta/test_data_tables.py`) on a small tree: `DATA_TABLES` is
    every table the migrations create but the three the cleanup reseeds."""
    tree = s.Tree(
        imports={}, slow={}, perf=(), sources={"migrations/versions/0001_initial.py": B13F_MIGRATION}
    )
    problems = s.data_tables_check(names, tree)
    if problem is None:
        assert problems == []
    else:
        assert len(problems) == 1 and problems[0].startswith(problem), problems


def test_docstring_states_the_table_rules() -> None:
    """Criterion 7."""
    text = " ".join((s.__doc__ or "").split()).lower()
    assert "read with its file's module-level constants" in text
    assert "the cleanup's `truncate` (`admin_truncate`) names no table" in text
    assert "a `data_tables`-only change" in text
    assert "every table the migrations create but the three the cleanup reseeds" in text
    assert "a `tools/` file counts as a whole, by the import graph, not by symbol (b13f d1 = a" in text


def test_a_tool_named_like_a_test_is_read_as_code() -> None:
    """A `tools/test_*.py` module isn't a test file (pytest collects `tests/` only): the naming walk reads its
    SQL like any tool's."""
    user = "tests/integration/test_credit_user.py"
    tree = s.Tree(
        imports={
            **B13F_TREE.imports,
            "tools.test_kit": frozenset(),
            "tests.integration.test_credit_user": frozenset(),
        },
        slow={**B13F_TREE.slow, user: 1},
        perf=(),
        sources={
            **B13F_SOURCES,
            "tools/test_kit.py": (
                'async def credit(conn):\n    await conn.execute("UPDATE wallets SET b = 1")\n'
            ),
            user: "from tools.test_kit import credit\n\n\nasync def test_a(conn):\n    await credit(conn)\n",
        },
    )
    assert s.table_reasons({"wallets"}, tree)[user] == "names table wallets through tools.test_kit.credit"


def test_tools_table_owner_reaches_file_wide() -> None:
    """Criterion 5, D1 = A (the owner, 27 Nov 2026): a `tools/` file whose SQL names a table counts as a whole
    for a new migration on it: its importers too, though they import a name with no SQL (`FLAG_KEYS`)."""
    tools = B13F_SOURCES["tools/dev_flags.py"].replace(
        "    assert set(flags) <= set(FLAG_KEYS)\n",
        '    assert set(flags) <= set(FLAG_KEYS)\n    await engine.execute("UPDATE notes SET x = 1")\n',
    )
    tree = s.Tree(
        imports=B13F_TREE.imports,
        slow=B13F_TREE.slow,
        perf=(),
        sources={**B13F_SOURCES, "tools/dev_flags.py": tools},
    )
    chosen = b13f_migration("notes", tree)
    assert chosen.migrations[NEW] == ["touches notes", "  named by tools/dev_flags.py (notes)"]
    assert chosen.files["tests/integration/test_flag_keys.py"] == [
        f"{NEW}: notes → tools/dev_flags.py: imports tools.dev_flags"
    ]
    assert chosen.files["tests/integration/test_paid.py"] == [  # and by the naming walk, through its symbols
        f"{NEW}: names table notes through tests._db.paid_flags_on"
    ]


def test_another_helpers_truncate_still_names_its_tables() -> None:
    """Review m1: only the cleanup's `TRUNCATE` names no table (it cascades with its triggers off, before
    every DB test); another helper's `TRUNCATE` can fail on a new foreign key or truncate guard: it names."""
    helper = "tests/_outbox.py"
    user = "tests/integration/test_relay.py"
    tree = s.Tree(
        imports={
            **B13F_TREE.imports,
            "tests._outbox": frozenset(),
            "tests.integration.test_relay": frozenset(),
        },
        slow={**B13F_TREE.slow, user: 1},
        perf=(),
        sources={
            **B13F_SOURCES,
            helper: 'async def reset(conn):\n    await conn.execute("TRUNCATE wallets")\n',
            user: "from tests._outbox import reset\n\n\nasync def test_a(conn):\n    await reset(conn)\n",
        },
    )
    assert b13f_migration("wallets", tree).files[user] == [
        f"{NEW}: names table wallets through tests._outbox.reset"
    ]


@pytest.mark.parametrize(
    ("sql", "named"),
    [
        ("truncate table users", ""),
        ("TRUNCATE ONLY users, wallets", ""),
        ("DO $$ BEGIN TRUNCATE users; INSERT INTO wallets VALUES (1); END $$", "wallets"),
        ("TRUNCATE users CASCADE; DELETE FROM wallets", "wallets"),
    ],
)
def test_the_truncate_skip_keeps_the_statements_other_names(sql: str, named: str) -> None:
    """Review n4: every spelling of `TRUNCATE` names none; the names after other keywords still count."""
    source = f'async def admin_truncate(conn):\n    await conn.execute("{sql}")\n'
    assert s._tables_named(source, {"users", "wallets"}, whole_file=False, truncate=False) == named
