"""B13a: every clock read and deadline in the tests (stub: built next)."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Kind = Literal["bound", "guard", "race", "scaled", "data", "measures", "perf-only"]


@dataclass(frozen=True, slots=True)
class Found:
    name: str
    perf: bool
    hits: frozenset[str]
    refs: frozenset[str]


@dataclass(frozen=True, slots=True)
class Timed:
    kind: Kind
    why: str
    bound_ms: float | None = None
    seen_ms: float | None = None


def scan_source(rel: str, source: str, modules: Collection[str] = ()) -> dict[str, Found]:
    raise NotImplementedError


def scan_tree(root: Path) -> dict[str, Found]:
    raise NotImplementedError


def problems(found: Mapping[str, Found], listed: Mapping[str, Timed]) -> dict[str, list[str]]:
    raise NotImplementedError
