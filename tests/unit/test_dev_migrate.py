"""B27b D1: `make dev`'s migrate step (`tools/dev_migrate.py`): its stops before any database is touched.

The upgrade itself, on an empty and an older database, and the unknown-revision stop on a real one are in
`tests/integration/test_b27b_dev_data.py`."""

from __future__ import annotations

import pytest

from tools.dev_migrate import (
    MigrateRefusedError,
    alembic_config,
    known_revisions,
    migrate,
    unknown_message,
    unknown_revisions,
)


def test_known_revisions_has_one_head() -> None:
    known, heads = known_revisions(alembic_config())
    assert len(heads) == 1 and heads <= known
    assert "0001_initial" in known


def test_known_revisions_pass() -> None:
    known, heads = known_revisions(alembic_config())
    assert unknown_revisions([], known) == []
    assert unknown_revisions(sorted(heads), known) == []
    assert unknown_revisions(["0014_phone_login"], known) == []


def test_unknown_revision_is_named() -> None:
    known, _ = known_revisions(alembic_config())
    assert unknown_revisions(["0099_from_a_worktree"], known) == ["0099_from_a_worktree"]
    message = unknown_message(["0099_from_a_worktree"])
    assert "0099_from_a_worktree" in message and "make dev stops here" in message


@pytest.mark.parametrize("env", ["staging", "production", ""])
def test_migrate_refuses_outside_dev_test_before_connecting(env: str) -> None:
    # an unroutable URL: the refusal comes before any connection
    with pytest.raises(MigrateRefusedError, match="DROP_ENV dev or test"):
        migrate("postgresql+asyncpg://nobody:secret@203.0.113.1:1/none", env=env)
