<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0170 — The required test legs run in pytest-xdist workers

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

## More information

- #1904; the audit #1903 (`.github/workflows/test-parallel-audit.yml`, PR #2005); #1902
  (`scripts/compare_test_reports.py`); #1997 (the fast exit on macOS and Windows).
- coverage.py 7.17.2, "Measuring sub-processes" and `[run] patch`:
  <https://coverage.readthedocs.io/en/7.17.2/subprocess.html>.
- pytest-xdist 3.9.0, distribution modes and `--max-worker-restart`:
  <https://pytest-xdist.readthedocs.io/en/stable/distribution.html>.
- ADR-0072 (coverage floors), ADR-0163 (sprint projects).

## Amendment, 2026-12-22 — the Windows leg has nine workers, in three shifts of three (#2118)

Three workers still run tests at a time, with `--dist load` and `--max-worker-restart 0`, in
one pytest session that writes one JUnit report. What changes is how long a worker lives.

**The problem.** A worker keeps much of what its tests made, because a closed shell is not
freed (#2095). At the end of the Windows leg each of the three workers held 4.5 to 8.3 GiB, and
7 to 11 GiB were in the pagefile of the 16 GiB runner (the probe of #2118, runs 51119409965 and
51148184011). Code that reads the kept memory then waits for the disk: a full pass of the
cyclic collector took 12 s to 143 s for 5 s to 8 s of computing, and tests that take under 5 s
in most runs took up to 313 s. A `qtbot` wait limit or a wall-clock bound that such a stall ran
into failed, in a different test each time: 10 of the 34 Windows legs that ended on 2026-12-22
before 14:00 UTC. With the collector's full passes only between tests (`tests/conftest.py`, the
first part of #2118), one of 20 legs still failed a 60 s wait, because the memory was still
more than the runner has. pytest-xdist 3.9.0 has no option that ends a worker after some tests
and starts a new one; it starts a worker again only after a crash.

**The decision.** The Windows leg starts nine workers (`-n 9`), and the step sets
`TETHER_TEST_SHIFTS` to `3`. Where that variable is set, `tests/conftest.py` gives pytest-xdist
its scheduler through the hook `pytest_xdist_make_scheduler`: the `LoadScheduling` of
pytest-xdist, with the workers in shifts. The first three workers run the tests of every third
module, in the order of collection, and end, which gives their memory back. When the last of
them has ended, the next three, which did nothing since they collected the tests, run the
tests of the modules after those, and then the last three run the rest. In a shift the tests
go to the next free worker, as before. `tests/test_marker_contract.py` pins both values: the
worker count is three times the number of shifts, on the Windows leg alone.

**Why three shifts.** Two shifts were measured first (`-n 6`, 12 runs of the leg with the
probe, run 51157672070). All 12 passed, with the same 13,581 passed and 72 skipped tests as the
leg of `main`. A worker held 2.8 to 5.4 GiB at the end of its shift, and the pagefile held 3.8
to 5.0 GiB at the end of the first shift, against 7 to 11 GiB before. That is still more
memory than the runner has: one wait stood still for 24 s of its 60 s limit there. The mean
worker held 6.3 GiB after a whole leg and 3.7 GiB after half of one, which is about 1.1 GiB
that does not depend on the tests and about 5.2 GiB for a whole leg of them. By that, three
workers with a third of the tests each hold about 8.5 GiB, and the six that wait hold about
0.4 GiB each, which the runner has. The pull request of #2118 holds the runs of the leg in
three shifts.

**Consequences.**

- The modules alternate between the shifts, so each shift gets about a third of each group of
  modules that the order of collection puts together (`test_gui_*`, `test_shell_*`).
- A test never shares a worker with a test of a module of another shift. The order of tests in
  a worker still differs between runs, as the decision above says.
- A worker of a later shift holds about 0.4 GiB while it waits. Windows can move that to the
  pagefile, so the hook of `tests/conftest.py` reads it back before the worker's first test.
- The scheduler is a subclass of a class of pytest-xdist and uses its attributes (`pending`,
  `node2pending`, `collection`). CI pins pytest-xdist 3.9.0; a newer version must pass the
  tests of `tests/test_session_setup.py`, which run a small directory in four workers and two
  shifts.
- A worker that dies still fails the leg at once (`--max-worker-restart 0`), in each shift.
- The Linux and macOS legs stay in one process, as above.
- The shifts are not the repair of the cause. When a closed shell is freed (#2095), three
  workers for the whole leg are enough again, and this amendment can go.

**Rejected.**

- **Two pytest sessions in the step, each with half of the modules.** Ten of ten runs passed
  (run 51155494438), but the step then has two commands and two reports, and the skip budget
  and the test times read one (`scripts/check_skips.py`, `scripts/test_times.py`).
- **Longer wait limits in the tests.** The stalls are minutes long at the worst, and a limit
  that long no longer tells a slow test from a hung one (#2118: no test is weakened).

## Amendment, 2026-12-25 — the macOS leg runs in three workers (#2074)

The macOS leg takes the worker options `-n 3 --dist load --max-worker-restart 0`, in place of the
six processes of ADR-0176. It has no shifts: the three workers run the whole leg. The Windows
leg keeps its nine workers in three shifts. The Linux leg keeps its six processes until #2037 is
fixed (#2075). No test, marker, floor, budget, `faulthandler_timeout` or time limit changes.

**Why it is safe now.** Four causes kept this leg out of workers or made workers no faster:

- **#2007**, a GUI test that timed out in macOS workers. PR #2087 repaired its wait.
- **#2008**, a benchmark helper that replaced an error with `EPERM` on macOS. PR #2079 fixed it.
- **#2089**, theme tests that ran many times slower in macOS workers. A change of the theme
  restyles every window that is alive in the process, and a closed window was never freed. PR
  #2191 (#2095) frees the closed windows. The slowest of those tests then took about 3 s in
  workers. With 20 and 40 closed windows kept on purpose it took 52 s and 218 s.
- **The memory.** The runner has 7 GiB. With the closed windows freed, the whole tier in three
  workers held 3.6 and 3.7 GiB in all its processes together, and one process held 3.5 GiB
  (audit run 51550273574, main `b7ee931a`). So one shift fits, and the shifts of the Windows leg
  are not needed here.

In that audit run, three runs in three workers took 22 to 23 minutes and one process took 57. No
worker crashed, and the outcomes were those of the one process. This change merges only after ten
runs of the leg in workers pass at the head of its pull request. The description of that pull
request records the time and the peak memory of each run, and the comparison of the test ids and
outcomes with a run of `main`.

**Consequences.**

- `tests/test_marker_contract.py` requires the workers on macOS and Windows and refuses them on
  Linux. It also refuses shifts or processes on the macOS leg.
- The order of the tests in a macOS worker now differs between runs, as on Windows.
- Each worker builds the font list of matplotlib once while it collects the tests, because the
  three import matplotlib at the same moment. They build it side by side, so the leg waits about
  as long as for one list.

## Amendment, 2026-12-27 — the Linux leg runs in three workers (#2075)

The Linux leg takes the options of the macOS leg, `-n 3 --dist load --max-worker-restart 0`, in
place of the six processes of ADR-0176. Its command stays under `coverage run` and now ends with
`$TEST_WORKER_OPTIONS`. It has no shifts: the three workers run the whole leg. The Windows leg
keeps its nine workers in three shifts. No test, marker, floor, budget, `faulthandler_timeout` or
time limit changes.

**Why it is safe now.**

- **#2037**, the segmentation fault that kept this leg out of workers. A closed movie panel left
  its OpenGL context current on the GUI thread. When the garbage collector freed that context on
  a different thread, Qt kept a pointer to it and crashed at the next window that it destroyed.
  PR #2193 releases the context when the panel closes. Ten Linux runs of the whole tier in three
  workers under coverage then passed with no crash, in 17.5 to 28.6 minutes (run 51801012931).
- **#2231**, the crash dump of a worker that was interrupted while it started. PR #2326 fixed it.
- **The memory.** The runner has 16 GiB. The whole tier in three workers under coverage, on a
  Linux machine with four cores and 16 GiB, held 1.9, 2.5 and 2.2 GiB in the workers and 0.3 GiB
  in the controller at their peaks. So one shift fits.

This change merges only after ten runs of the leg in workers pass at the head of its pull
request. The description of that pull request records the time and the peak memory of each run,
and the comparison of the test ids and outcomes with a run of `main`.

**Each worker checks what its tests left open.** A process of a split run fails when its tests
leave a project owner, a lock guard or a splash screen open (ADR-0176). The Linux leg was the
last one that made this check. So each worker now reads the same three registries at its end and
sends what it found to the controller, and the controller fails the run. The run names the
worker and the registry, and not the test. The Windows and macOS legs make the check too.

**Consequences.**

- `tests/test_marker_contract.py` requires the workers on every leg, the shifts on Windows alone,
  and refuses the variable of ADR-0176 on every leg.
- The order of the tests in a Linux worker now differs between runs, as on the other two legs.
- A run in workers on the computer of a developer makes the check of the registries too.

## Amendment, 2026-12-29 — the Windows leg runs in four workers, without shifts (#2602)

The Windows leg takes the worker options `-n 4 --dist load --max-worker-restart 0`, in place of
the nine workers in three shifts of the amendment of 2026-12-22. The four workers run the whole
leg. `tests/conftest.py` has no scheduler of its own any more, and nothing reads
`TETHER_TEST_SHIFTS`. The Linux and macOS legs keep their three workers. No test of the
application, marker, floor, budget, `faulthandler_timeout` or time limit changes. The title of
this record no longer gives a number of workers, because the legs do not have the same number.

**Why the shifts can go.** They gave back the memory that a worker kept, because a closed shell
was not freed. PR #2191 (#2095) frees it, and the amendment of 2026-12-22 says that the shifts
can go then. #2547 measured both settings on the same machine, in four jobs (run 52419896706):

| Processor | Tests in three shifts | Tests in four workers | Memory in use, shifts and four workers |
|---|--:|--:|---|
| EPYC 7763 | 39.9 min | 38.5 min | 7.99 and 7.90 of 15.99 GiB |
| EPYC 9V45 | 21.0 min | 21.5 min | 8.23 and 8.26 of 15.99 GiB |
| EPYC 9V74 | 29.2 min | 25.5 min | 8.02 and 8.04 of 15.99 GiB |
| EPYC 7763 | 41.6 min | 39.3 min | 8.29 and 8.12 of 15.99 GiB |

The largest of the four workers held 1.65 GiB, where a worker of the whole leg held 4.5 to
8.3 GiB before #2095. All eight runs passed, no worker crashed, and
`scripts/compare_test_reports.py` found no difference between the two settings.

**Why four workers.** The runner has four cores. The audit of #1903 measured 15.4 of 16 GiB in
use with four workers, and this record chose three for that reason. That was before #2095 too.
The gain is small, 1.9 minutes at the median, because each test takes longer when four run at a
time. The reason for this change is the simpler setup and not the time. On Linux a fourth worker
saved 1.1 minutes, so that leg keeps three.

This change merges only after ten runs of the leg pass at the head of its pull request, with no
crashed worker and none longer than 45 minutes. The description of that pull request records
the time, the processor and the peak memory of the workers of each run.

**Consequences.**

- The repository has no subclass of a pytest-xdist class any more, so a new version of
  pytest-xdist needs no check against one.
- Five cases of tests that checked only the shifts go from `tests/test_session_setup.py`. One
  test stays there, which checks that the scheduler is the one of pytest-xdist.
- `tests/test_marker_contract.py` pins four workers on Windows and three on Linux and macOS, and
  refuses `TETHER_TEST_SHIFTS` on the step and on the job.
- Any two modules can now share a worker on Windows, as on the other two legs.
- If a worker holds much more memory again, the memory report of each leg shows it (#2096). The
  shifts are in the history of this repository at `a238eb82`.
