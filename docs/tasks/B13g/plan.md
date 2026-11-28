# B13g plan — the slow-run stack dump by default

**auto-approved** (chain mode, /pm). D1–D4 take the spec's recommended answers under **the owner's standing
approval (27 Nov 2026)**: D1 = A (`tools/heavy.py` left out), D2 = A (name each test: `--verbosity=1`, see
below), D3 = A (no real-timeout test in the suite; a one-off manual proof in the report instead), D4 = A (no
`make perf` log file; the flag only).

Branch `task/B13g` from `main` at bef68ca. No contract, no migration, no golden, no new dependency.

## Criteria → tests

| # | Criterion | Test(s) |
|---|---|---|
| 1 | gate's "fast tests"/"slow tests" and verify's "pytest" carry `-o faulthandler_timeout=600` | `tests/meta/test_slow_runs_dump.py::test_every_gate_and_verify_pytest_step_has_the_flag` (file and full selections); `tests/unit/test_gate.py::test_a_fallback_runs_every_slow_test` (its `argv[-1]` check now "no test file in argv"); `make gate DRY=1` in the report |
| 2 | `tools.perf.pytest_argv` carries it | `tests/unit/test_perf_tool.py::test_every_run_dumps_its_stacks_past_ten_minutes`, meta `test_perf_pytest_has_the_flag` |
| 3 | Makefile `check` and `smoke-reconcile` carry it | meta `test_every_makefile_pytest_call_has_the_flag` |
| 4 | a step with a log writes both streams, in order, to file and terminal, returns the exit code | meta `test_tee_keeps_everything_in_order`, `test_run_step_tees_a_step_with_a_log` |
| 5 | a hang past the timeout leaves `Timeout` and stacks in the log | D3 = A: not in the suite; manual proof in the report (a 4 s asyncio test, timeout 2 s, through `gate.run_step`) |
| 6 | the check fails without the flag | meta `test_the_check_fails_without_the_flag` |
| 7 | `make check` green, meta test green, `make gate DRY=1` quoted; `make gate` owed | report |

Extra guards: `test_the_slow_runs_name_each_test_and_keep_their_output` (logs and `--verbosity=1`),
`test_load_and_chaos_have_no_dump` (D1 held on purpose), `test_no_other_tool_runs_pytest` (a new tool that runs
pytest must be added).

## Files

- `tools/runlog.py` (new): `FAULTHANDLER` (`-o faulthandler_timeout=600`, one constant), `NAMED`
  (`--verbosity=1`), `tee(argv, log, env=, cwd=, out=)`: Popen, stdout+stderr merged, `os.read` chunks flushed
  to the file and the terminal, `PYTHONUNBUFFERED=1`, a header and an `==> exit N` line.
- `tools/gate.py`: `Step.log`; verify's "pytest" (flag, `--verbosity=1`, `build/verify-pytest.log`), "fast
  tests" (flag), "slow tests" (flag, `--verbosity=1`, `build/gate-slow.log`, the flag before the file list);
  `run_step` tees a step with a log; the dry run prints `> log`.
- `tools/perf.py`: `pytest_argv` gets the flag (both A/B sides use the working tree's argv).
- `Makefile`: `check` and `smoke-reconcile` get the literal flag.
- `tests/meta/test_slow_runs_dump.py` (new), `tests/unit/test_gate.py`, `tests/unit/test_perf_tool.py`.
- CLAUDE.md: not changed (the Commands lines stay true).

## Deviation from the brief, and why

- **`--verbosity=1`, not `-v`.** `addopts` has `-q`; a plain `-v` only cancels it (verbosity 0, dots), checked
  by hand. `--verbosity=1` sets it outright, so each test id prints as the test starts.
- The fast step gets the flag but no log (spec: the slow and verify steps); verify's pytest log holds the fast
  tests too, at one line per test.

## Backlog rows taken

§4 "A slow run that hangs names no test" (B23d report §2.1), minus the optional hunt (left in §4).

## Gates and panel

`make check`, the new meta test, `make gate DRY=1` (owner, 27 Nov 2026: no `make gate`/`perf`/`verify` for
now; `make gate` owed, §3). `make perf AB=main`: not required (`tools/` is no perf path). Reviewer:
concurrency-clock.

## Risks

- The dump is per test (setup → teardown): a hang in collection, session start or the last teardown after the
  final test gets none. Not claimed.
- A legit test over 600 s prints a false dump and is not killed (the smoke test is ~300 s).
- The tee streams; a kill keeps what was written (flushed every chunk). The child gets the same signals as
  before (same process group).
- No new clock read in tests (B13a): none of the new tests time anything.

## Doc conflicts

None.
