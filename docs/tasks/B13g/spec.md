# B13g — the slow-run stack dump by default

**Status:** listed from B23d's report (§2.1, §3 and §4 proposals) and BACKLOG §4 "No task yet" (the hang row,
/pm, 28 Nov 2026). Not approved yet. The owner's standing approval (27 Nov 2026) takes the recommended answers.
**Depends on:** nothing (B13b's `tools/gate.py`, B13's `tools/perf.py`, both merged)
**Blocks:** nothing outright. Wanted before the next long slow run and before the owed full `make verify`
(BACKLOG §3, B18's row)
**Read first:** `docs/tasks/B23d/report.md` (§2.1 the hung run, lines ~87 and ~250 the proposal),
`docs/tasks/BACKLOG.md` (§4, the row "A slow run that hangs names no test"), `tools/gate.py` (`STEPS`'
"pytest", `scoped_steps`' "fast tests" and "slow tests", `run_step`), `tools/perf.py` (`pytest_argv`,
`run_pytest`), `Makefile` (`check`, `smoke-reconcile`), `tests/unit/test_gate.py`, `tests/unit/test_perf_tool.py`

## Goal

A slow pytest run that hangs leaves every thread's stack and the name of the test it was in, in a file under
`build/`, with no extra step by whoever ran it. Today B23d's first run of its 10 slow files hung over an hour at
~5 % CPU and was stopped with SIGABRT; the dump was lost because pytest was piped through `grep`, and `-q` names
no test while it runs. Two later runs passed (182 in 9:52), so the cause (a lock wait or a Docker stall) is
unproven.

## Scope

- **The flag.** pytest's own `-o faulthandler_timeout=600` (no new dependency: the built-in `faulthandler`
  plugin; per test, from its setup to its teardown; it dumps and does not kill) in:
  - `tools/gate.py`: `STEPS`' "pytest" (`make verify`), `scoped_steps`' "fast tests" and "slow tests"
    (`make gate`);
  - `tools/perf.py`: `pytest_argv` (`make perf`, both sides of `AB=`);
  - `Makefile`: `smoke-reconcile` (slow, ~5 min) and `check` (fast; harmless, and one rule is simpler to keep).
  One constant (`FAULTHANDLER_TIMEOUT_S = 600` in `tools/gate.py`, or a shared `-o` pair) so the places can't
  drift; the Makefile writes the literal and the meta test holds it equal.
- **The log.** The slow step of `make gate` and the "pytest" step of `make verify` write their full output,
  stdout and stderr together, unfiltered, to `build/gate-slow.log` / `build/verify-pytest.log` while still
  printing it (a tee in `run_step`, line by line, flushed, so a kill keeps what was written). The faulthandler
  dump goes to pytest's stderr, so it lands in the same file. A `Step` field names the log; steps without one
  run as today.
- **The name of the hung test.** The slow step (and verify's pytest) prints each test id as it starts (`-v`, or
  `-o console_output_style=classic` with `-rA`: the plan picks, D2), so the log's last line before a dump names
  the test.
- **The meta test.** `tests/meta/test_slow_runs_dump.py` (fast, no DB): every pytest argv `tools/gate.py` builds
  (`STEPS`, `scoped_steps` on a file selection and on a full one), `tools/perf.py`'s `pytest_argv`, and every
  Makefile recipe line that runs `pytest` carries `faulthandler_timeout=600`; the slow and verify steps name a log
  under `build/`.

**Not here:** `pyproject.toml`'s `addopts` (a change there is a fallback file that selects every slow test:
B13b); `tools/heavy.py` (`make load` / `make chaos`: a scenario runs longer than 10 min by design, so a dump there
is noise; D1); hunting the hang itself (a follow-up: B23d report §2.1's 10 files, run with the flag a few times).

## Criteria

1. `make gate DRY=1` prints `-o faulthandler_timeout=600` on the "fast tests" and "slow tests" steps; a dry run
   of `tools.gate`'s `STEPS` (unit test) shows it on "pytest". Proof: `tests/unit/test_gate.py` (its
   `slow.argv[-1] == "junit_duration_report=call"` check moves to "the file list is empty") and the meta test.
2. `tools.perf.pytest_argv` carries the flag. Proof: `tests/unit/test_perf_tool.py`.
3. `Makefile`'s `check` and `smoke-reconcile` carry it. Proof: the meta test reads the Makefile.
4. `run_step` with a log writes everything the child prints, stdout and stderr, to the file and to the terminal,
   and returns the child's exit code. Proof: a unit test on a tiny child (`sys.executable -c …` printing to both
   streams, exit 3), no clock read.
5. A child that hangs past the timeout leaves `Timeout (0:…)!` and a `File "…"` stack in the log. Proof: a unit
   test running a one-test pytest in `tmp_path` with `-o faulthandler_timeout=1` and a test that sleeps 3 s,
   marked `perf` or listed in `tests/meta/timed_in_verify.py` per B13a (the plan says which; recommended: not
   built, the faulthandler is pytest's and criterion 4 proves the plumbing; D3).
6. The meta test fails on a copy of the argv without the flag (a negative case in the same file).
7. `make check` green; the new meta test green; `make gate DRY=1` quoted in the report. `make gate` owed at the
   owner's word (BACKLOG §3).

## Decisions (recommended answers taken under the standing approval, 27 Nov 2026)

- **D1** `tools/heavy.py`: A = leave it out (load scenarios run past 10 min by design) · B = add with a longer
  timeout (e.g. 3600). Recommended A.
- **D2** naming the running test: A = `-v` on the slow and verify pytest steps (the terminal and the log get one
  line per test) · B = classic progress style + `-rA` · C = nothing (the dump alone). Recommended A.
- **D3** criterion 5's real-timeout test: A = not built · B = built, `perf`-marked. Recommended A.
- **D4** `make perf`'s output to a file too: A = no (its junit and `build/perf.json` stay the record; the flag
  alone) · B = `build/perf-<side>-<round>.log`. Recommended A.
