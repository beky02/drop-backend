"""The contract's version (B16a; moved out of `app/entrypoints/api.py` by B19a, so a change to the reader
alone reaches no perf path): the API's `version` is `contracts/openapi.yaml`'s `info.version` (the image ships
it), so a contract bump never edits code."""

from __future__ import annotations

import functools
import re
from pathlib import Path
from typing import Final

CONTRACT_PATH: Final = Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml"
_SEMVER = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


def read_contract_version(text: str) -> str:
    """`info.version` of the contract's text: the `version:` key directly under the top-level `info:` block
    (its first child's indent), never one nested deeper or in another block. A line scan, not a YAML load, so
    `create_app` stays cheap; comment lines and a comment after `info:` are skipped. No such key, or one that
    isn't `x.y.z` → ValueError."""
    lines = iter(text.splitlines())
    for line in lines:
        if line.split("#", 1)[0].rstrip() == "info:":
            break
    else:
        raise ValueError("the contract has no top-level info block")
    indent: str | None = None
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        lead = line[: len(line) - len(line.lstrip(" "))]
        if not lead:
            break  # the next top-level key: the info block ended
        if indent is None:
            indent = lead
        if lead == indent and line.lstrip(" ").startswith("version:"):
            value = line.split(":", 1)[1].strip().strip("'\"")
            if _SEMVER.fullmatch(value) is None:
                raise ValueError("the contract's info.version is not x.y.z")
            return value
    raise ValueError("the contract's info block has no version")


@functools.cache
def contract_version(path: Path = CONTRACT_PATH) -> str:
    """The contract's `info.version` (B16a), read once per process."""
    return read_contract_version(path.read_text(encoding="utf-8"))
