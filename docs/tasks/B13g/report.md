# B13g report — the slow-run stack dump by default

Branch `task/B13g` from `main` at bef68ca. No contract, no migration (head 0017), no golden file, no new
dependency, no app code.

## 1. What changed

- **`tools/runlog.py`** (new):
  - `FAULTHANDLER` is pytest's own `-o faulthandler_timeout=600`, kept in one constant.
  - `NAMED` is `--verbosity=1`.
  - `tee(argv, log, env=, cwd=, out=)` runs the child with stdout and stderr merged. It copies the output
    unfiltered and flushed per chunk to the terminal and to the log, with a header line and an
    `==> exit N` line. The previous run's log is kept as `<log>.1`.
  - On Ctrl-C, `tee` keeps copying for up to 30 s, so pytest's interrupt traceback and summary still land.
    Then it kills what is left, writes `==> interrupted, exit N` and re-raises. A second Ctrl-C stops the wait.
  - If the terminal reader goes away (BrokenPipe), only the terminal copy stops. If the log can't be written
    (disk full), that is said once and the run goes on.
  - Copying ends at the pipe's end, or 2 s after the child exits if something it started still holds the pipe.
- **`tools/gate.py`**:
  - `Step.log` is a new field.
  - `make verify`'s "pytest" step gets the flag, `--verbosity=1`, and the log `build/verify-pytest.log`.
  - `make gate`'s "fast tests" get the flag.
  - "slow tests" get the flag, `--verbosity=1`, and the log `build/gate-slow.log`. The flag sits before the
    file list.
  - `run_step` runs a step that has a log through `tee`. The dry run prints `> <log>`.
- **`tools/perf.py`**: `pytest_argv` gets the flag. Both sides of `AB=` use the working tree's argv, and
  `faulthandler_timeout` is a built-in ini option on `main` too.
- **`Makefile`**: `check` and `smoke-reconcile` get the literal `-o faulthandler_timeout=600`.
- **Tests**:
  - New: `tests/meta/test_slow_runs_dump.py`, 14 tests, all fast.
  - Changed: `tests/unit/test_gate.py`. The fallback check that read `argv[-1]` now asserts "no `tests/` path
    in argv".
  - Changed: `tests/unit/test_perf_tool.py`, with one new test.

D1–D4 follow the spec's recommended answers (the owner's standing approval, 27 Nov 2026):
- `tools/heavy.py` is left out. A meta test holds that choice on purpose.
- The running test is named with `--verbosity=1`.
- There is no real-timeout test in the suite.
- `make perf` gets no log file.

## 2. Criteria ↔ evidence

| # | Evidence |
|---|---|
| 1 | Meta `test_every_gate_and_verify_pytest_step_has_the_flag` (file and full selections), `test_gate.py::test_a_fallback_runs_every_slow_test`; `make gate DRY=1` below |
| 2 | `test_perf_tool.py::test_every_run_dumps_its_stacks_past_ten_minutes`, meta `test_perf_pytest_has_the_flag` |
| 3 | Meta `test_every_makefile_pytest_call_has_the_flag` |
| 4 | Meta `test_tee_keeps_everything_in_order`, `test_run_step_tees_a_step_with_a_log`, `test_large_output_on_both_streams_is_kept_whole` (> 128 KiB, both streams, in order) |
| 5 | Not in the suite (D3 = A). Manual proof, §2.1 |
| 6 | Meta `test_the_check_fails_without_the_flag` |
| 7 | `make check`: 3,758 passed, 1 skipped, 5 xfailed (69 s), lint-imports 6 kept; the meta file 14 passed; `make gate DRY=1` below. `make gate` **owed** |

### 2.1 Manual proofs, run once and not in the suite

**The test that hung is named.** A one-test pytest ran in the scratchpad. Its test was
`async def test_waits_on_a_lock(): await asyncio.sleep(…)`, run with `-o faulthandler_timeout=2`, through
`gate.run_step`. The log line was
`…/test_hang.py::test_waits_on_a_lock Timeout (0:00:02)!`, followed by every thread's `File "…"` stack. The
main thread was in `selectors.select` ← `asyncio.base_events._run_once` ← `pytest_asyncio`. That confirms the
lead's point: the coroutine is on no stack, so the dump can't name the test without `--verbosity=1`. The
verbose line before it does.

**Ctrl-C keeps pytest's own report.** The same tee'd run was started in its own process group, and SIGINT was
sent to the group after 5 s. The log then holds:
1. the dump;
2. `!!! KeyboardInterrupt !!!`;
3. `asyncio/runners.py:123: KeyboardInterrupt`;
4. `no tests ran in 4.56s`;
5. `==> interrupted, exit 2`.

`tee` re-raised the interrupt.

### 2.2 `make gate DRY=1` (the selection)

```
make gate: 9 changed paths (the working tree against its merge base with main)
slow tests: 2 of 158 files, 8 of 2508 tests
  tests/meta/test_b13_gate.py  [3]          (tools/*.py and the new meta test: in tests/meta/; imports tools.gate)
  tests/meta/test_gates_catch_violations.py  [5]
perf: no perf path changed
select no slow test: Makefile, docs/tasks/B13g/plan.md, docs/tasks/B13g/spec.md, tests/unit/test_gate.py, tests/unit/test_perf_tool.py
  fast tests: … --cov-fail-under=100 -o faulthandler_timeout=600
  slow tests: … -o junit_duration_report=call -o faulthandler_timeout=600 --verbosity=1 tests/meta/test_b13_gate.py tests/meta/test_gates_catch_violations.py  > build/gate-slow.log
  perf: (no perf path changed)
```

`make perf AB=main` is not required, because `tools/` is not a perf path.

The Makefile change selects no slow test. Its `smoke-reconcile` line only gains the flag, and the meta test
reads it.

## 3. Review (concurrency-clock)

No BLOCKER. One MAJOR, fixed:
- **MAJOR: Ctrl-C lost pytest's last output and orphaned it.**
  - Fixed with a drain, then kill-and-reap in `finally`, the log's ending line, and a re-raise.
  - Covered by `test_ctrl_c_keeps_what_the_child_prints_after_it` and the manual SIGINT proof.

MINORs fixed:
- A failed write stopped the run. The writers now fail independently (`test_a_reader_that_goes_away_stops_only_the_terminal_copy`).
- An inherited pipe could hang `tee` after pytest exited. It now stops 2 s after the child exits.
- A re-run wiped the earlier log. It is now kept as `.1` (`test_the_previous_log_is_kept`).

NITs:
- `PYTHONUNBUFFERED`: its docstring now says it keeps stdout in order with stderr and the dump.
- The large-output test was added.

Left as they are:
- The tee'd steps write to a pipe, so pytest loses colour and wraps at 80 columns. This is harmless, and the
  log file is the record.
- The meta test finds a tool or recipe that runs pytest by the literal word `"pytest"`. A tool that names
  pytest through a variable, or a Makefile `$(PYTEST)`, would slip past. That is acceptable for now.

## 4. Limits, not claimed

- The dump is per test, from setup to teardown. A hang during collection, session start or the teardown after
  the last test gets none.
- A legitimate test past 600 s prints a false dump and is not killed. The smoke test takes about 300 s.
- The hang in B23d itself is unexplained. That hunt is the follow-up.

## 4a. Merge of main (B21b, d9f4161, contract 0.13.17)

`main` merged into `task/B13g` at `60ed500`, no conflict: B21b touched none of B13g's files (its `tools/`-side
change is `tests/meta/timed_in_verify.py` only). After the merge: `make check` 3,844 passed, 1 skipped, 5
xfailed (101 s), lint-imports 6 kept; the B13g tests (meta, `test_gate.py`, `test_perf_tool.py`) 55 passed;
`make gate DRY=1` the same selection: 2 of 158 slow files, 8 of 2,514 tests, no perf path.

## 5. Gates that didn't run

- `make gate`. At the owner's word (27 Nov 2026), there is no `make gate`, `perf` or `verify` for now.
  `make gate` is owed for this branch: 2 slow files, 8 tests, plus the static steps and every fast test.
- `make perf`: not required.
- `make verify`: at the owner's word.

## 6. Board changes for the merge (for /pm; the project-lead's close, read-only, 28 Nov 2026)

**BACKLOG §1, append:**
```
- [ ] **B13g** — concurrency-clock on `d69870a`: 0 BLOCKER, 1 MAJOR (Ctrl-C lost pytest's last output and orphaned it), 3 MINOR (a failed write stopped the run; a held pipe could hang `tee`; a re-run wiped the log), 2 NIT; all fixed in `242a1ae` (`tools/runlog.py`, tests); no reviewer re-read it. `make check` 3,758 passed on `242a1ae`; `make gate` owed (§3).
```

**BACKLOG §3, the combined `make gate` row (line ~356):** "… B23e and B23d" → "… B23e, B23d and B13g";
"all eleven" → "all twelve"; "for B23d, 28 Nov 2026" → "for B23d and B13g, 28 Nov 2026";
`make gate DIFF=12a1bd2..4a08492` (or B21b's extension of it) → `make gate DIFF=12a1bd2..<B13g merge>`; add "B13g's branch alone: 2 of 158
slow files, 8 tests, perf: no perf path changed (`make gate DRY=1` on `242a1ae`; `DIFF=bef68ca..<merge>` on its
own)" and "the slow logs are `build/gate-slow.log` / `build/verify-pytest.log` (`.1` the run before); never
pipe through `grep`".

**BACKLOG §4:** remove the row "A slow run that hangs names no test" (lines ~814–823; closed by B13g).

**BACKLOG §4 "No task yet", add:**
```
- [ ] Hunt B23d's slow-run hang: run B23d report §2.1's 10 slow files a few times (the flag is now the default), then read `build/gate-slow.log` and `.1` after a hang (the test is the last `--verbosity=1` line before `Timeout`). A hang in collection, session start or the last teardown gets no dump — B13g report §4, §6 — optional, at the owner's word (a long run), before the owed full `make verify` (§3, B18's row)
- [ ] `tests/meta/test_slow_runs_dump.py` finds pytest runs by the literal word `"pytest"`: a tool that names it through a variable, or a Makefile `$(PYTEST)`, slips past — B13g concurrency-clock (left), report §3 — the next task that changes `tools/gate.py`, `tools/perf.py` or the Makefile's pytest recipes
```

**README "## Next up":** B13g out of Next (merged `<sha>`, in flight line); **Next:** B20b (the entry-fee
tick, 0018, perf) after B21b's merge; Your asks / Owed before launch: `make gate DIFF=12a1bd2..<B13g merge>`
in place of `..4a08492`, and "a full `make verify` (timed margins; slow logs in `build/`)". The lead's full
text is in the shared notes, `B13g-handover.md`.

**Drift (lead):** `task/B09a` is still an unmerged branch (superseded by B09g); deletable at the owner's word.
