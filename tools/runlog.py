"""B13g: a slow pytest run that hangs must name its test.

- `FAULTHANDLER`: pytest's own `-o faulthandler_timeout=600` (no new dependency). A test that runs past
  10 min has every thread's stack written to pytest's stderr; the run goes on. `make gate`'s, `make verify`'s
  and `make perf`'s pytest calls all carry it (`tests/meta/test_slow_runs_dump.py` holds them to it). It is
  not in `pyproject.toml`: a change there selects every slow test (B13d).
- `NAMED`: `--verbosity=1` prints each test id as the test starts (`addopts` has `-q`, which a plain `-v`
  only cancels). With asyncio the hung test's coroutine is on no thread's stack, so the dump alone can't name
  it: the log's last id before the dump does.
- `tee`: a step's whole output, stdout and stderr in the order written, both to the terminal and to a file
  under `build/`, never filtered. A dump survives a caller that pipes the run through `grep` (B23d's hang).

    code = tee(argv, Path("build/gate-slow.log"), env=env)
"""

from __future__ import annotations

import os
import subprocess  # nosec B404 - fixed commands of our own, never a shell
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import BinaryIO, Final

FAULTHANDLER_SECONDS: Final = 600
FAULTHANDLER: Final = ("-o", f"faulthandler_timeout={FAULTHANDLER_SECONDS}")
NAMED: Final = ("--verbosity=1",)
_CHUNK: Final = 65536


def tee(
    argv: Sequence[str],
    log: Path,
    *,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    out: BinaryIO | None = None,
) -> int:
    """Run `argv`, copying its output, unfiltered, to `out` (the terminal) and to `log`; its exit code.

    Every chunk is flushed to both as it comes, so a run killed mid-way leaves everything it wrote.
    `PYTHONUNBUFFERED=1`: a Python child writing to a pipe would otherwise hold its output back."""
    sink = sys.stdout.buffer if out is None else out
    log.parent.mkdir(parents=True, exist_ok=True)
    child_env = {**(os.environ if env is None else env), "PYTHONUNBUFFERED": "1"}
    with log.open("wb") as file:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S %z")
        file.write(f"==> {stamp} {cwd or Path.cwd()}: {' '.join(argv)}\n".encode())
        file.flush()
        with subprocess.Popen(  # noqa: S603  # nosec B603
            list(argv), cwd=cwd, env=child_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        ) as child:
            stream = child.stdout.fileno() if child.stdout else -1  # stdout=PIPE above: never -1
            while chunk := os.read(stream, _CHUNK):
                file.write(chunk)
                file.flush()
                sink.write(chunk)
                sink.flush()
            code = child.wait()
        file.write(f"==> exit {code}\n".encode())
    return code
