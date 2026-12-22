<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0176 — The macOS and Linux test legs run as six pytest processes, one after another

- **Status:** accepted
- **Date:** 2026-12-22 (the maintainer asked for this change in a chat session, outside the sprint map)
- **Deciders:** bioedca
- **PRD anchor:** §12.6 (CI merge gate)
- **Milestone:** none (cross-cutting)

## Context and problem statement

On 2026-12-22 the merge queue merged three pull requests in 22 hours. The macOS leg of the
`test` job set that pace. From 2026-12-20 to 2026-12-22 a leg that ran to its end took 132
minutes at the median, against a limit of 150. On 2026-12-22 five legs of merge-queue
candidates were stopped at the limit at 92 to 95 % with no failed test. The account runs at
most five macOS jobs at a time. Five runners finish 2.3 such legs in an hour, and 4.0 legs an
hour arrived that day, so a leg waited up to 294 minutes for a runner. The Linux leg took 44
to 87 minutes against a limit of 90.

The time is not the time of the tests. A closed application window is never freed (#2095), so
one pytest process keeps every window that its tests built. In job 157857204143 the last tenth
of the tests took 64 of 131 minutes, and 73 gaps of more than 20 s between two tests added up
to 72 minutes. The macOS runner has 7 GiB of memory. One audit run of #1903 got a macOS runner
with 14 GiB and ended the whole session in 1,929 s, where runners with 7 GiB took 3,691 s and
4,769 s. No cleanup inside a process gives the memory back. The pull request of #2118 tried
one that delivered the scheduled deletions after each test, and it crashed inside Qt on Linux
and on Windows. Only the end of the process frees it.

How does a leg stay inside the memory of its runner until #2095 is fixed, with the same tests,
the same required checks and no more macOS jobs?

## Decision drivers

- No test, assertion, tolerance or timeout changes, and every test still runs once on each leg.
- The pinned command of the `test` job, its one JUnit report and the names of the required
  checks stay as they are. The skip budget and the coverage floors read what they read before.
- The standing decisions of the maintainer hold. No leg is split into more jobs, because each
  macOS job waits for one of five runners. The macOS and Linux legs get no parallel workers
  before #2089 and #2037 are fixed.
- The change does not wait for the files that another sprint holds (#2095 needs GUI modules).

## Considered options

1. One command runs several pytest processes in turn, each on a part of the test modules
   (chosen).
2. pytest-xdist workers that work one at a time, in shifts (the scheduler that #2118 adds for
   the Windows leg).
3. pytest-xdist workers that work at the same time on the macOS and Linux legs (ADR-0170).
4. More jobs for each leg.
5. Free the closed windows (#2095).
6. A longer time limit, or larger runners.

## Decision outcome

Option 1. The step `Run tests` sets `TETHER_PYTEST_PROCESSES` to `6` on the macOS and Linux
legs. The command of the step does not change. `tests/_pytest_processes.py`, a pytest plugin
that `tests/conftest.py` loads, reads the number:

- The `pytest` command becomes a parent that runs no test. It starts six pytest processes, one
  after another, each with the same arguments and `--process-part I/6`.
- A process with that option leaves out the test modules of the other parts. The test modules
  of each folder, sorted by name, go to the parts in turn, so every module is in exactly one
  part. A test from a file that the option did not leave out, and that belongs to another part,
  is deselected.
- Each process ends before the next one starts, so no process holds what an earlier one built.
- The parent joins the six JUnit reports into the one report that the command names. A test in
  two reports is an error. A process that ended normally with no report is an error.
- The exit status is that of one process: `0` when every process passed, `1` when a test
  failed, and the status of the first process that ended in another way.

The number is six because of the 7 GiB of the macOS runner. On Linux, one process held 5.6 GiB
after 898 GUI tests and 10.9 GiB after 1,429 (#2095), about 8 MiB for each GUI test. The
macOS leg runs about 1,800 such tests, so one of six processes holds about 2.3 GiB.

The Windows leg does not take this. Its tests run in pytest-xdist workers (ADR-0170), and #2118
bounds their memory in its own way.

### Consequences

- The memory of a leg is bounded by its largest part, not by the whole leg. A full pass of the
  garbage collector and a change of the theme read one sixth of the windows.
- The tests that run do not change. `tests/test_pytest_processes.py` holds the plugin to one
  run of each test, and `tests/test_marker_contract.py` pins the number and the legs that get
  it. `scripts/check_skips.py` reads the joined report against the same budget.
- The Linux leg still measures coverage. `coverage run` measures each process through the
  subprocess patch of ADR-0170, and `coverage combine` joins the data files as before.
- A fixture of session scope is built once in each process. The percentage that `pytest -v`
  prints starts again in each process, and the report holds six `testsuite` elements.
- The parts hold equal numbers of modules, not equal times. A part can take longer than
  another.
- `--maxfail` above 1 counts in each process. `-x` stops the run at the first failed process.
- A test that passed only because a test of another module ran before it now fails where the
  two are in different processes. Such a dependence is a defect of the test.
- Two mechanisms now end a process to give memory back: this one, and the shifts of the
  Windows workers. Joining them is work for Sprint C2, with the time limits of #2097.
- When #2095 is fixed, the number can go down. The variable set to `1`, or not set, is one
  ordinary process.

## Pros and cons of the rejected options

- **Workers one at a time.** It needs one worker process for each shift from the start, and
  each holds the collected tests while it waits. It runs the macOS tests inside pytest-xdist
  workers, where the theme tests took 5 to 23 times as long (#2089). On Linux it runs workers
  under coverage, where a worker crashed in 2 of 6 runs with no known cause (#2037). The
  processes of option 1 are the ordinary processes that these two legs run today.
- **Workers at the same time.** The direction of ADR-0170, blocked by #2089 and #2037. Three
  workers on a runner with 7 GiB also hold three sessions at once.
- **More jobs for each leg.** Each macOS job waits for one of five runners, the maintainer
  decided against it on 2026-12-12, and the required checks would change their names.
- **Free the closed windows.** The cause, and still wanted. It changes GUI modules that another
  sprint holds, and the holders are not yet known (#2095).
- **A longer limit or larger runners.** The limit rose from 90 to 150 minutes on 2026-12-16
  (#2069) and the leg reached it again in six days. A longer leg also holds one of the five
  runners for longer. Larger runners are a cost that the maintainer decided against.

## More information

- Issues #2094 (the macOS leg nearly doubled), #2095 (a closed window is never freed), #1886
  (garbage collector passes of 20 to 40 s on macOS), #2089, #2037, #2118, #2097.
- ADR-0170 (workers, and coverage of subprocesses), ADR-0172 (the modules that run on the Linux
  leg only), ADR-0135 (the merge queue).
- The measurements of 2026-12-22 come from the GitHub API and the job logs of that day: 108
  macOS legs, of which 54 ran to a verdict.
