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

  The previous run's file is kept as `<name>.1`, so a re-run to reproduce a hang keeps the first one.
- Ctrl-C (review, MAJOR): the terminal's SIGINT reaches pytest too; `tee` keeps copying for up to
  `GRACE_SECONDS` while pytest prints its interrupt traceback (where the run was stuck) and its summary, then
  kills what is left, writes `==> interrupted, exit N` and re-raises. A second Ctrl-C ends the wait.
- A sink that goes away (`make gate | head`) stops only the terminal copy; a log that can't be written (a full
  disk) is reported once and the run goes on. The copying ends at the pipe's end, or `_LINGER_SECONDS` after
  pytest exits if something it started still holds the pipe.

    code = tee(argv, Path("build/gate-slow.log"), env=env)
"""

from __future__ import annotations

import contextlib
import os
import select
import subprocess  # nosec B404 - fixed commands of our own, never a shell
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import BinaryIO, Final

FAULTHANDLER_SECONDS: Final = 600
FAULTHANDLER: Final = ("-o", f"faulthandler_timeout={FAULTHANDLER_SECONDS}")
NAMED: Final = ("--verbosity=1",)
GRACE_SECONDS: Final = 30.0
_LINGER_SECONDS: Final = 2.0
_CHUNK: Final = 65536


class _Copies:
    """The two writers, each dropped on its own failure, never the run."""

    def __init__(self, file: BinaryIO, sink: BinaryIO) -> None:
        self.file: BinaryIO | None = file
        self.sink: BinaryIO | None = sink

    def write(self, chunk: bytes) -> None:
        if self.file is not None:
            try:
                self.file.write(chunk)
                self.file.flush()
            except OSError as error:
                self.file = None
                self._say(f"\n[tee: the log stopped: {error}]\n".encode())
        self._say(chunk)

    def note(self, line: str) -> None:
        """A line of our own, in the log only."""
        if self.file is not None:
            with contextlib.suppress(OSError):
                self.file.write(f"==> {line}\n".encode())
                self.file.flush()

    def _say(self, chunk: bytes) -> None:
        if self.sink is not None:
            try:
                self.sink.write(chunk)
                self.sink.flush()
            except (BrokenPipeError, ValueError):  # a closed reader or a closed file
                self.sink = None


def _pump(fd: int, child: subprocess.Popen[bytes], copies: _Copies, until: float | None = None) -> None:
    """Copy `fd` until its end, until `until` (monotonic), or `_LINGER_SECONDS` after the child exits."""
    exited_at: float | None = None
    while True:
        now = time.monotonic()
        if until is not None and now >= until:
            return
        if exited_at is None and child.poll() is not None:
            exited_at = now
        if exited_at is not None and now - exited_at >= _LINGER_SECONDS:
            return
        ready, _, _ = select.select([fd], [], [], 0.5)
        if ready:
            chunk = os.read(fd, _CHUNK)
            if not chunk:
                return
            copies.write(chunk)


def _rotate(log: Path) -> None:
    if log.exists():
        log.replace(log.with_name(log.name + ".1"))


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
    `PYTHONUNBUFFERED=1`: a Python child writing to a pipe would otherwise hold its stdout back, out of order
    with what it (and the faulthandler) write to stderr."""
    sink = sys.stdout.buffer if out is None else out
    log.parent.mkdir(parents=True, exist_ok=True)
    _rotate(log)
    child_env = {**(os.environ if env is None else env), "PYTHONUNBUFFERED": "1"}
    with log.open("wb") as file:
        copies = _Copies(file, sink)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S %z")
        copies.note(f"{stamp} {cwd or Path.cwd()}: {' '.join(argv)}")
        child = subprocess.Popen(  # noqa: S603  # nosec B603
            list(argv), cwd=cwd, env=child_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        fd = child.stdout.fileno() if child.stdout else -1  # stdout=PIPE above: never -1
        ending = "exit"
        try:
            _pump(fd, child, copies)
        except KeyboardInterrupt:
            ending = "interrupted, exit"
            with contextlib.suppress(KeyboardInterrupt):  # a second Ctrl-C: stop waiting
                _pump(fd, child, copies, until=time.monotonic() + GRACE_SECONDS)
            raise
        finally:  # any way out: nothing left running, the ending in the log
            if child.poll() is None:
                child.kill()
            code = child.wait()
            if child.stdout:
                child.stdout.close()
            copies.note(f"{ending} {code}")
    return code
