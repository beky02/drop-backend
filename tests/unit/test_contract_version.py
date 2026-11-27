"""B16a (plan §3.5, BACKLOG §4 B16c concurrency-clock MINOR 5): the API's version is the contract's
`info.version`, read from `contracts/openapi.yaml`, so a contract bump never edits
`app/entrypoints/api.py`. B19a: the reader is `app/shared/contract_version.py` (off the perf paths)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.entrypoints.api import create_app
from app.shared.contract_version import CONTRACT_PATH, contract_version, read_contract_version


def test_reads_the_contracts_info_version() -> None:
    expected = yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))["info"]["version"]
    assert contract_version() == expected
    assert create_app().version == expected


def test_only_the_info_blocks_own_version_counts() -> None:
    text = (
        "openapi: 3.1.0\n"
        "servers:\n"
        "  - url: x\n"
        "    version: 9.9.9\n"  # another block's key
        "info:\n"
        "  title: DROP API\n"
        "  description: |\n"
        "    version: 8.8.8\n"  # deeper, inside the description
        "\n"
        '  version: "1.2.3"\n'
        "paths: {}\n"
    )
    assert read_contract_version(text) == "1.2.3"


def test_comments_are_skipped() -> None:
    """Concurrency-clock NIT 5: a comment after `info:` or at any indent inside the block is no key."""
    text = "info:  # the API\n# a note at column 0\n  title: DROP API\n    # deeper\n  version: 4.5.6\n"
    assert read_contract_version(text) == "4.5.6"


@pytest.mark.parametrize(
    "text",
    [
        "openapi: 3.1.0\npaths: {}\n",  # no info block
        "info:\n  title: DROP API\npaths:\n  version: 1.2.3\n",  # the block ends before a version
        "info:\n  title: DROP API\n  version: next\n",  # not x.y.z
        "info:\n  title: DROP API\n    version: 1.2.3\n",  # deeper than the block's keys
    ],
)
def test_no_version_fails(text: str) -> None:
    with pytest.raises(ValueError):
        read_contract_version(text)


def test_a_missing_contract_fails(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        contract_version.__wrapped__(tmp_path / "openapi.yaml")
