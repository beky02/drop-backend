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
        "app.modules.bids.router": {"app.modules.bids.service"},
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
    "CREATE TABLE wallets (user_id uuid REFERENCES users)",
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
            'def upgrade() -> None:\n    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")\n',
            "names no table a migration creates: every slow test",
        ),
        (
            "from migrations.names import TABLES\n\n"
            'GRANTS = [f"GRANT SELECT ON {t} TO drop_readonly" for t in TABLES]\n',
            "a table name it can't tell (ON {…}): every slow test",
        ),
        (
            'def upgrade(table: str) -> None:\n    op.execute(f"ALTER TABLE {table} ADD COLUMN x int")\n',
            "a table name it can't tell (ALTER TABLE {…}): every slow test",
        ),
        (
            "import sqlalchemy as sa\n\n\ndef upgrade() -> None:\n"
            '    op.add_column("nowhere", sa.Column("x", sa.Text()))\n',
            "a table name it can't tell (op.add_column(…) names no table a migration creates): "
            "every slow test",
        ),
    ],
)
def test_new_migration_it_cant_read_runs_every_slow_test(source: str, reason: str) -> None:
    chosen = new_migration(source)
    assert chosen.full == [f"{NEW}: {reason}"]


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
    assert s.known_tables(tree) == {"users", "wallets", "bids", "feature_flags", "offers", "purses"}


def test_trigger_links() -> None:
    """0001's trigger on `bids` runs `require_feature_flag()`, whose body reads `feature_flags`. A `{t}`
    trigger table resolves too (`forbid_mutation` reads no table, so it links nothing)."""
    links, guards = s.trigger_links(TREE)
    assert links == {"feature_flags": {"bids"}}
    assert guards == {"require_feature_flag": {"bids"}, "forbid_mutation": {"bids"}}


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
        "  + bids (a trigger on it reads feature_flags)",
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
        "  + bids (its trigger runs require_feature_flag())",
    ]
    assert "tests/integration/test_bids.py" in chosen.files


def test_migration_on_other_tables_runs_no_perf() -> None:
    """Criterion 3 (D2): only a table of the bid transaction makes a migration a perf path."""
    chosen = new_migration(ALTER_USERS)
    assert (chosen.perf_paths, chosen.perf) == ([], {})
    assert "users" not in s.BID_TABLES and {"bids", "ledger_entries", "wallets"} <= s.BID_TABLES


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
        },
    )
    owners = s.table_owners({"users", "wallets", "idempotency_keys"}, tree)
    assert owners == {
        "app/modules/users/": {"users"},
        "app/modules/wallet/": {"wallets"},
        "app/shared/idempotency.py": {"idempotency_keys"},
        "app/modules/reports/": {"users", "wallets", "idempotency_keys"},
    }
    assert s.table_owners({"feature_flags"}, TREE)["tools/dev_flags.py"] == {"feature_flags"}


def test_describe_names_the_migration() -> None:
    chosen = new_migration(ALTER_USERS)
    shown = s.describe(chosen, s.Tree(imports=IMPORTS, slow=SLOW, perf=PERF, sources=SOURCES))
    assert f"  new migration {NEW}:\n    touches users\n      named by app/modules/users/ (users)" in shown
    assert "perf: no perf path changed" in shown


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
    named = set().union(*s.table_owners(known, tree).values())
    assert known - named == set()
    assert known >= s.BID_TABLES


def test_every_applied_migration_reads() -> None:
    """The reading holds on the real migrations: each one names a table, and nothing it computes is unread."""
    tree = _real_tree()
    known = s.known_tables(tree)
    for path, source in s._migration_sources(tree).items():
        read = s.migration_tables(source, known)
        assert read.tables and read.unread == (), path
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
