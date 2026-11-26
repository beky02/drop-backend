"""B13b criteria 1 and 4: `make gate`'s selection is a pure function of the changed paths and the tree.

A small fake tree: two modules (`bids` uses `wallet` through its interface), a shared file, an entrypoint,
test helpers, a conftest that hands out a fixture, a router, and the slow and perf tests that use them."""

from __future__ import annotations

from collections.abc import Mapping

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
    "tests/_db.py": "def clean_db():\n    return 1\n",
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
}
TREE = s.Tree(imports=IMPORTS, slow=SLOW, perf=PERF, sources=SOURCES)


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
    for path in (
        "tests/conftest.py",
        "pyproject.toml",
        "uv.lock",
        "migrations/versions/0013_x.py",
        "docker-compose.yml",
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
    assert "slow tests: 3 of 14 files, 6 tests" in shown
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
