<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0170 — The required test legs run in three pytest-xdist workers, Linux once #2037 is fixed

- **Status:** accepted
- **Date:** 2026-12-13
- **Deciders:** bioedca
- **PRD anchor:** §12.6 (CI merge gate); NFR-REPRO
- **Milestone:** none (cross-cutting; Sprint C1, charter #1917)

## Context and problem statement

Each leg of the required `test` matrix ran about 13,300 tests in one pytest process: 29 to 48
minutes on Linux, 48 to 69 on Windows and 31 to 74 on macOS for the whole job, against a
`timeout-minutes` of 90 (#1904; the push runs of `main` on 2026-12-13). Setup takes under 90
seconds, and the standard runners have three or four cores, of which the legs used one. The
audit of #1903 (ADR-free, `test-parallel-audit.yml`) ran the tier in workers 27 times and found
three tests whose outcome changed, each tracked (#2007, #2008, #2009). How does each leg use its
cores, with the same tests, the same marker expression, the same coverage floors and the same
skip budget?

## Decision drivers

- The maintainer accepted `pytest-xdist` as a test-only dependency on 2026-12-12: pip-pinned in CI
  as pytest and coverage are, never in a conda lock, recorded in an ADR.
- Nothing about what the tests check may change: the same test ids, outcomes and skip reasons as
  the serial run (`scripts/compare_test_reports.py`, #1902), coverage floors held (ADR-0072),
  the skip budget read from one report (#726), a hung test's stack still printed (#1643).
- The required checks keep their names and number; the maintainer decided on 2026-12-12 that
  no leg is split into more jobs without a steering answer, since each macOS job waits in the
  macOS runner queue.
- Memory: in the #1903 audit, four workers used up to 15.2 of 15.6 GiB on the Linux runner and
  15.4 of 16 GiB on Windows. A runner that runs out of memory kills a worker.
- Files outside the C1 fence stay as they are where possible: `tests/test_coverage_floors.py`
  and `CONTRIBUTING.md` pin the Linux command `coverage run -m pytest -v -m "<expression>"`.

## Considered options

- **A. pytest-xdist in each leg, three workers, `--dist load`, `--max-worker-restart 0`.**
- B. Split each leg into several jobs, each running a part of the tests.
- C. pytest-xdist with four workers on Linux and Windows (`-n 4`), or `-n auto`.
- D. Another distribution mode: `loadfile`, `loadscope` or `worksteal`.
- For coverage under workers: **E1. coverage's own `patch = ["subprocess"]`**; E2. pytest-cov;
  E3. a start-up hook that only the CI step writes.

## Decision outcome

Chosen: **A with E1.** The `test` job pip-installs `pytest-xdist==3.9.0` beside pytest, and the
pytest line that the Windows and macOS legs share ends, after the JUnit report, with the step
variable `TEST_WORKER_OPTIONS`, which is `-n 3 --dist load --max-worker-restart 0` on Windows and
empty elsewhere. The Linux leg stays in one process until #2037 is fixed, and the macOS leg
until #2007 is fixed (below); everything each needs to move is already here, so moving each is
one line.

- **Version 3.9.0** (2026-12-08): the version the #1903 audit ran; its usage errors keep exit
  code 4 under workers.
- **Three workers.** It leaves the memory margin that four lacked on Linux and Windows, and macOS
  runners have three cores. One count keeps one command.
- **`--dist load`** hands each test to the next free worker. It balances the long modules best,
  and it is the order in which the audit compared every worker run with the serial run.
- **`--max-worker-restart 0`.** A worker that dies fails the leg (the test is reported as the
  one running when the worker crashed), and no other worker runs it again, so a crash is never
  hidden by a retry.
- **Coverage (E1).** `patch = ["subprocess"]` in `[tool.coverage.run]` (coverage 7.10 and later;
  CI pins 7.17.2) starts coverage in each Python subprocess, the workers among them, and sets
  `parallel = True`, so each process writes its own data file. The report step runs
  `coverage combine` before `coverage json`. The Linux command stays
  `coverage run -m pytest -v -m "<expression>"`.
- **Each worker saves its coverage data when its session ends.** pytest-xdist gives a worker 10
  seconds to exit once the tests are done and then kills it; coverage saves a process's data only
  at exit, and a worker that holds a large GUI session took longer than that, so the first run
  lost the data of its workers and fell below the floors (89.3 % against 95). A
  `pytest_sessionfinish` hook in `tests/conftest.py` saves the data of a measured worker before
  the worker reports that it finished. It reads `coverage` from `sys.modules` and imports
  nothing, so a run without coverage, and the sidecar and deep environments, are untouched.
- **Linux stays in one process for now (#2037).** In the PR's runs a Linux worker died twice of a
  segmentation fault in Qt, both times at the same statement while a test built the main window,
  once in the merge-queue run: two crashes in six Linux runs with workers and coverage, none in
  the ten Linux worker runs of the #1903 audit (no coverage), none serially. The cause is not
  found. A crash every third run would fail pull requests that did nothing wrong, so the Linux leg
  keeps its serial command with coverage until #2037 is fixed. The subprocess patch, the
  `coverage combine` step and the worker save hook stay: they are what a Linux worker run needs,
  and in one process they change nothing (the serial run at this tree kept 96.5 % and every floor).
- **macOS stays in one process for now (#2007).** After the Linux change the merge queue removed
  the PR three times in a row for the macOS leg alone: each time a GUI test in
  `tests/test_shell_idealize_project.py` waited 10 seconds for a fake fit to finish and timed out,
  twice the test #2007 names. That made 3 failures in 4 macOS worker runs at that head, against 1
  in 9 in the #1903 audit and none in the last 11 serial macOS runs. Merged that way it would fail
  most queue runs of later pull requests, so the macOS leg keeps its serial command until #2007
  is fixed.
- **The contract.** `tests/test_marker_contract.py` pins the shared command, ending in
  `$TEST_WORKER_OPTIONS`, and the variable: the worker options on Windows, empty elsewhere.
  Anything after them (`--collect-only`, `-k`, `|| true`), another distribution, a restart
  count, a dropped worker option, or workers on Linux or macOS fails the pin, as a changed marker
  expression does.
- **The sidecar job (#1909)** may use the same pin, `pytest-xdist==3.9.0`, pip-installed in that
  job only (it needs Python 3.10 or later and pytest 7 or later, which that job has). Whether the
  live fits run well in workers is #1909's measurement, not this record's.

### Consequences

- Good: the Windows leg uses the cores its runner has; the leg times are in PR #2021. Linux and
  macOS keep their times until #2037 and #2007 are fixed.
- Good: no test, marker, floor, budget or required check changes; `faulthandler_timeout` still
  prints the stack of a hung test from inside its worker, and `timeout-minutes` still ends the
  job. A drill on a throwaway commit showed both (PR #2021).
- Trade-off: the subprocess patch applies to every coverage run that reads `pyproject.toml`.
  Subprocesses that tests start are now measured too, so some per-file numbers go up (the PR
  compares them). The monthly mutation run read one data file, so `scripts/run_mutation.py` now
  runs `coverage combine` after its coverage run. The local command in `CONTRIBUTING.md` needs no
  change: `coverage json` combines the files itself.
- Trade-off: the order of tests differs between runs. A test that depends on order or shared
  state can change its outcome; the #1903 audit found three, and new ones are issues like those.
- Follow-up: `timeout-minutes` stays 90 until ten runs measure the new legs (the C1 checkpoint);
  the local gate text of `AGENTS.md` and `CONTRIBUTING.md` is a later issue.

## Pros and cons of the rejected options

- **B. More jobs per leg.** Each job repeats the 90-second setup, adds required checks or a
  combining job, and deepens the macOS queue. The maintainer reserved it for a steering answer.
- **C. Four workers, or `-n auto`.** Four reached 15.2 to 15.4 GiB of the 16 GiB runners in the
  audit. `-n auto` starts one worker for each physical core of the runner, so the worker count
  would be a property of the runner rather than of the commit. (`-n 0` turns xdist off, which is
  why the contract refuses it.)
- **D. Other modes.** `loadfile` and `loadscope` keep each module on one worker, so the longest
  module sets the leg's time. `worksteal` was not audited.
- **E2. pytest-cov.** It saves and combines the worker data by itself, but it is a second new
  test tool and it changes the Linux command that `tests/test_coverage_floors.py` and
  `CONTRIBUTING.md` pin.
- **A Linux leg that stays serial, for good.** Coverage would need no worker hook, but the leg
  would keep its 30 to 48 minutes. It is serial only until #2037 is fixed (above), and macOS only
  until #2007 is fixed.
- **E3. A CI-only start-up hook.** No `pyproject.toml` line, but more workflow code that nothing
  in the repository does yet, and a second copy of the coverage settings.

## Amendment, 2026-12-18 — the macOS leg runs in workers (#2074)

The macOS leg now takes the same worker options as Windows: `TEST_WORKER_OPTIONS` is
`-n 3 --dist load --max-worker-restart 0` on every leg but Linux, and the contract pin requires
them on macOS and Windows and refuses them on Linux. The Linux leg keeps its serial command
until #2037 is fixed, as above. No test, marker, floor, budget, `faulthandler_timeout` or time limit
changes; the macOS `timeout-minutes` of #2069 stays 150.

Why it is safe now. The macOS leg stayed in one process for #2007, and the #1903 audit had one
more macOS worker finding, #2008. Both are fixed:

- **#2007** (PR #2087, merged 2026-12-18 as `cea2fc6`). The cause was not the fake fit, which
  ends in about 0.3 seconds, but the wait: pytest-qt's `waitUntil` fails when one turn of the
  event loop holds the main thread past its 10 seconds, and on a loaded macOS runner single turns
  of 3.6 to 7.2 seconds were measured. The tests of `tests/test_shell_idealize_project.py` now
  wait for the fit's own future first, with no event loop, and then for the window to apply it,
  each with a 60-second limit; no assertion changed. In that PR's verification run the module
  passed 40 times of 40 on macOS (20 serial, 20 in three workers beside three busy processes), and
  the whole tier passed twice of twice in three workers.
- **#2008** (PR #2079, merged 2026-12-17 as `d658fae`). `run_child` in `benchmarks/bench.py`
  keeps the original error when macOS answers `EPERM` for the process group of a child that has
  already exited, so that test no longer fails at random under workers.

The pull request of #2074 records ten runs of the macOS leg in workers at its head, each job with
its time, and the comparison of test ids and outcomes with a serial macOS run of `main`
(`scripts/compare_test_reports.py`).

## More information

- #1904; the audit #1903 (`.github/workflows/test-parallel-audit.yml`, PR #2005); #1902
  (`scripts/compare_test_reports.py`); #1997 (the fast exit on macOS and Windows).
- coverage.py 7.17.2, "Measuring sub-processes" and `[run] patch`:
  <https://coverage.readthedocs.io/en/7.17.2/subprocess.html>.
- pytest-xdist 3.9.0, distribution modes and `--max-worker-restart`:
  <https://pytest-xdist.readthedocs.io/en/stable/distribution.html>.
- ADR-0072 (coverage floors), ADR-0163 (sprint projects).
